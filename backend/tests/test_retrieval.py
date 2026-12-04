import hashlib
import math
from datetime import date

import pytest
from qdrant_client import QdrantClient

from app.core.config import Settings
from app.db import repository as repo
from app.ingestion.schemas import AcademicLevel, Chunk, DocumentInfo, University
from app.retrieval.bm25 import BM25Doc, BM25Index, tokenize
from app.retrieval.fusion import rrf
from app.retrieval.indexing import build_bm25_index, index_document
from app.retrieval.retriever import HybridRetriever
from app.retrieval.vector_store import QdrantStore, point_id

# ---------------------------------------------------------------- fusion / bm25 unit tests


def test_rrf_scores_and_order():
    out = dict(rrf([["a", "b", "c"], ["b", "c", "d"]], k=60))
    assert out["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert out["a"] == pytest.approx(1 / 61)
    ranked = [i for i, _ in rrf([["a", "b", "c"], ["b", "c", "d"]], k=60)]
    assert ranked[:2] == ["b", "c"]  # appears high in both lists -> beats a single first place
    assert set(ranked) == {"a", "b", "c", "d"}


def test_rrf_is_deterministic_on_ties():
    assert rrf([["x"], ["y"]]) == rrf([["x"], ["y"]])
    assert [i for i, _ in rrf([["x"], ["y"]])] == ["x", "y"]


def test_tokenizer_keeps_numbers_and_stems_plurals():
    assert "2.00" in tokenize("CGPA below 2.00")
    assert tokenize("Courses") == tokenize("course")
    assert tokenize("policies") == tokenize("policy")
    assert "the" not in tokenize("the attendance")


def test_bm25_exact_term_and_document_filter():
    idx = BM25Index(
        [
            BM25Doc("a", 1, "Grade W is awarded on dropping a course"),
            BM25Doc("b", 1, "Probation applies when CGPA is below 2.00"),
            BM25Doc("c", 2, "Grade W for postgraduate students"),
        ]
    )
    assert idx.search("grade W", {1, 2}, 5)[0][0] in {"a", "c"}
    assert [c for c, _ in idx.search("grade W", {1}, 5)] == ["a"]  # filter honoured
    assert idx.search("zzzz-unknown", {1, 2}, 5) == []  # zero-score hits are dropped
    assert idx.search("the of", {1}, 5) == []  # query of stopwords only


# ---------------------------------------------------------------- retriever (fakes)


class FakeEmbedder:
    """Bag-of-hashed-words vectors: texts sharing words are close. No model download."""

    dim = 64

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for t in tokenize(text):
            v[int(hashlib.md5(t.encode()).hexdigest(), 16) % self.dim] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed_passages(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, q):
        return self._vec(q)


class LengthReranker:
    """Deterministic stand-in: prefers passages containing the most query words."""

    def score(self, query, passages):
        q = set(tokenize(query))
        return [len(q & set(tokenize(p))) / (len(q) or 1) for p in passages]


def _chunks(uni, level, version, topics):
    return [
        Chunk(
            chunk_id=f"{uni}-{level}-{version}:{i:04d}",
            university=University(uni),
            level=AcademicLevel(level),
            doc_title=f"{uni.upper()} {level.upper()} Handbook",
            version_label=version,
            source_file="x.pdf",
            chapter_number=3,
            chapter_title="Academic Deficiencies",
            section_label=f"Para {i + 1}",
            pdf_page_start=10 + i,
            pdf_page_end=10 + i,
            printed_page_start=str(6 + i),
            printed_page_end=str(6 + i),
            text=text,
            word_count=len(text.split()),
            content_hash="h",
        )
        for i, text in enumerate(topics)
    ]


UG_TOPICS = [
    "A student is placed on probation when the CGPA is less than 2.00.",
    "Attendance below 75 percent bars the student from the final examination.",
    "Hostel allotment is based on merit and distance from the campus.",
]
PG_TOPICS = [
    "A PhD student is withdrawn when CGPA remains below 3.50 after coursework.",
    "The thesis defence committee consists of the supervisor and external examiners.",
]


def _register(db, tmp_path, uni, level, version, topics, active=True, eff=None):
    f = tmp_path / f"{uni}-{level}-{version}.pdf"
    f.write_bytes(f"{uni}{level}{version}".encode())
    info = DocumentInfo(
        university=University(uni), level=AcademicLevel(level), title=f"{uni.upper()} {level.upper()} Handbook",
        version_label=version, source_file=f.name,
    )
    doc, _ = repo.register_document(db, info, f, _chunks(uni, level, version, topics), 50, uni.upper(), eff)
    if active:
        repo.activate_document(db, doc.id)
    db.commit()
    return doc


@pytest.fixture
def env(db, tmp_path):
    store = QdrantStore(QdrantClient(":memory:"), "test")
    emb = FakeEmbedder()
    return db, tmp_path, store, emb


def _retriever(db, store, emb, reranker=None):
    return HybridRetriever(store, emb, build_bm25_index(db), reranker, Settings(rerank_top_n=10, final_top_k=3))


def test_hybrid_search_finds_the_right_passage_and_filters_level(env):
    db, tmp, store, emb = env
    ug = _register(db, tmp, "nust", "ug", "v1", UG_TOPICS)
    pg = _register(db, tmp, "nust", "pg", "v1", PG_TOPICS)
    for d in (ug, pg):
        index_document(db, store, emb, d.id)
    r = _retriever(db, store, emb, LengthReranker())

    res = r.search(db, "when is a student placed on probation", universities=["nust"], level="ug")
    assert "probation" in res[0].text and res[0].level == "ug"
    assert all(x.level == "ug" for x in res)

    res_pg = r.search(db, "when is a student withdrawn CGPA", universities=["nust"], level="pg")
    assert res_pg and all(x.level == "pg" for x in res_pg)
    assert res_pg[0].printed_page_start == "6"  # citation metadata comes from PostgreSQL
    assert {"rrf", "rerank"} <= set(res[0].scores)


def test_superseded_and_draft_documents_are_never_served(env):
    db, tmp, store, emb = env
    old = _register(db, tmp, "nust", "ug", "Fall 2025", ["OLD RULE probation when CGPA below 1.50"], eff=date(2025, 8, 1))
    index_document(db, store, emb, old.id)
    new = _register(db, tmp, "nust", "ug", "Fall 2026", ["NEW RULE probation when CGPA below 2.00"], eff=date(2026, 8, 1))
    index_document(db, store, emb, new.id)  # old is superseded after activation
    draft = _register(db, tmp, "nust", "ug", "Fall 2027", ["DRAFT RULE probation CGPA"], active=False)
    index_document(db, store, emb, draft.id)

    r = _retriever(db, store, emb)
    res = r.search(db, "probation CGPA", universities=["nust"], level="ug", rerank=False)
    texts = " ".join(x.text for x in res)
    assert "NEW RULE" in texts
    assert "OLD RULE" not in texts and "DRAFT RULE" not in texts
    assert {x.version_label for x in res} == {"Fall 2026"}


def test_comparison_searches_each_university_separately(env):
    db, tmp, store, emb = env
    n = _register(db, tmp, "nust", "ug", "v1", UG_TOPICS)
    # A second university whose text is a much worse lexical match for the query.
    u = _register(db, tmp, "uog", "ug", "v1", ["Students shall maintain discipline.", "Probation rules apply to weak students."])
    for d in (n, u):
        index_document(db, store, emb, d.id)
    r = _retriever(db, store, emb)
    res = r.search(db, "probation CGPA", universities=["nust", "uog"], level="ug", top_k=2, rerank=False)
    assert {x.university for x in res} == {"nust", "uog"}
    assert sum(x.university == "uog" for x in res) >= 1


def test_chunk_missing_from_database_is_not_served(env):
    db, tmp, store, emb = env
    d = _register(db, tmp, "nust", "ug", "v1", UG_TOPICS)
    index_document(db, store, emb, d.id)
    # A stale vector whose chunk row no longer exists:
    store.upsert([("ghost:0001", d.id, emb.embed_query("probation CGPA ghost"))])
    r = _retriever(db, store, emb)
    res = r.search(db, "probation CGPA ghost", universities=["nust"], level="ug", rerank=False)
    assert "ghost:0001" not in [x.chunk_id for x in res]


def test_no_active_document_returns_nothing(env):
    db, tmp, store, emb = env
    d = _register(db, tmp, "nust", "ug", "v1", UG_TOPICS, active=False)
    index_document(db, store, emb, d.id)
    assert _retriever(db, store, emb).search(db, "probation", universities=["nust"], level="ug") == []
    assert _retriever(db, store, emb).search(db, "probation", universities=["uog"], level="ug") == []


def test_reindex_is_idempotent_and_dimension_mismatch_detected(env):
    db, tmp, store, emb = env
    d = _register(db, tmp, "nust", "ug", "v1", UG_TOPICS)
    index_document(db, store, emb, d.id)
    index_document(db, store, emb, d.id)
    assert store.count() == len(UG_TOPICS)  # no duplicates

    class Other(FakeEmbedder):
        dim = 32

    with pytest.raises(RuntimeError, match="dimension"):
        index_document(db, store, Other(), d.id)


def test_point_ids_are_deterministic():
    assert point_id("a:1") == point_id("a:1") != point_id("a:2")


# ---------------------------------------------------------------- keyword-only mode (no embeddings)


def test_search_works_without_embedder_using_bm25_only(db, tmp_path):
    d = _register(db, tmp_path, "nust", "ug", "v1", UG_TOPICS)
    r = HybridRetriever(None, None, build_bm25_index(db), LengthReranker(), Settings(final_top_k=3))
    res = r.search(db, "when is a student placed on probation", universities=["nust"], level="ug")
    assert "probation" in res[0].text
    assert all("dense" not in x.scores for x in res)  # no dense stage ran
    assert "bm25" in res[0].scores and "rerank" in res[0].scores
    with pytest.raises(RuntimeError, match="dense retrieval is disabled"):
        r.search(db, "probation", universities=["nust"], level="ug", mode="dense")
    assert d.id  # registered


def test_build_embedder_providers():
    from app.retrieval.embedder import GeminiEmbedder, build_embedder

    assert build_embedder(Settings(embedding_provider="none")) is None
    assert isinstance(build_embedder(Settings(embedding_provider="gemini", gemini_api_key="k")), GeminiEmbedder)
    with pytest.raises(ValueError, match="no embeddings API"):
        build_embedder(Settings(embedding_provider="deepseek"))
    with pytest.raises(ValueError, match="Unknown"):
        build_embedder(Settings(embedding_provider="bogus"))
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        build_embedder(Settings(embedding_provider="gemini", gemini_api_key=""))


# ---------------------------------------------------------------- Hugging Face (ONNX) embedder


class _FakeOnnxModel:
    """Stand-in for fastembed.TextEmbedding: records inputs, returns non-unit vectors."""

    def __init__(self, name):
        self.name, self.seen = name, []

    def embed(self, texts, batch_size=32):
        self.seen.append(list(texts))
        for t in texts:
            yield [3.0, 4.0] + [0.0] * 4  # norm 5, dim 6


def test_hf_embedder_prefixes_queries_only_and_normalises():
    from app.retrieval.embedder import BGE_QUERY_INSTRUCTION, HuggingFaceEmbedder

    holder = {}

    def factory(name):
        holder["m"] = _FakeOnnxModel(name)
        return holder["m"]

    e = HuggingFaceEmbedder("BAAI/bge-small-en-v1.5", model_factory=factory)
    assert "m" not in holder  # lazy: nothing loaded until first use
    q = e.embed_query("what is probation")
    p = e.embed_passages(["Probation. a. Definition", "Attendance"])
    seen = holder["m"].seen
    assert seen[0] == [BGE_QUERY_INSTRUCTION + "what is probation"]  # query side gets the instruction
    assert seen[1] == ["Probation. a. Definition", "Attendance"]  # passages are embedded as-is
    assert holder["m"].name == "BAAI/bge-small-en-v1.5"
    assert q[:2] == pytest.approx([0.6, 0.8]) and sum(x * x for x in p[0]) == pytest.approx(1.0)


def test_hf_embedder_dim_probe_and_query_cache():
    from app.retrieval.embedder import HuggingFaceEmbedder

    made = []
    e = HuggingFaceEmbedder("m", model_factory=lambda n: made.append(_FakeOnnxModel(n)) or made[-1])
    assert e.dim == 6
    e.embed_query("same question")
    e.embed_query("same question")
    assert sum(t == ["Represent this sentence for searching relevant passages: same question"] for t in made[0].seen) == 1


def test_build_embedder_huggingface_is_lazy_and_needs_no_key():
    from app.retrieval.embedder import HuggingFaceEmbedder, build_embedder

    e = build_embedder(Settings(embedding_provider="huggingface", embedding_model="BAAI/bge-small-en-v1.5"))
    assert isinstance(e, HuggingFaceEmbedder) and e._model is None  # constructing never downloads
    assert isinstance(build_embedder(Settings(embedding_provider="hf")), HuggingFaceEmbedder)


# ---------------------------------------------------------------- small-to-big neighbour expansion


def test_expand_neighbors_adds_same_paragraph_continuations_only(db, tmp_path):
    from app.db import repository as repo

    f = tmp_path / "x.pdf"
    f.write_bytes(b"x")
    info = DocumentInfo(university=University.NUST, level=AcademicLevel.UG, title="NUST UG Handbook", version_label="v1", source_file="x.pdf")
    chunks = _chunks("nust", "ug", "v1", [
        "Intro paragraph about something else entirely",       # 0  Para 1
        "Composition of SGC (1) Head (1x Senior Faculty)",     # 1  Para 2  (list starts here)
        "(2) 2 x Faculty Members (3) 1 x F3H co-opted member", # 2  Para 2  (list continues)
        "Duration of the redressal process is fifteen days",   # 3  Para 3
    ])
    chunks[1].section_label = chunks[2].section_label = "Para 2. Redressal"
    doc, _ = repo.register_document(db, info, f, chunks, 5, "NUST")
    repo.activate_document(db, doc.id)
    db.commit()
    r = HybridRetriever(None, None, build_bm25_index(db), None, Settings(final_top_k=3))

    hits = r.search(db, "faculty members F3H co-opted", universities=["nust"], level="ug", top_k=1, rerank=False)
    assert [h.text[:12] for h in hits] == ["(2) 2 x Facu"]
    expanded = r.expand_neighbors(db, hits)
    assert [h.text[:14] for h in expanded] == ["Composition of", "(2) 2 x Facult"]  # previous chunk, then the hit
    assert expanded[0].scores == {"neighbor": 1.0} and expanded[0].ordinal == 1 and expanded[1].ordinal == 2
    assert all("Intro paragraph" not in h.text and "Duration" not in h.text for h in expanded)  # other paragraphs excluded


def test_expand_neighbors_respects_budget_and_never_duplicates(db, tmp_path):
    from app.db import repository as repo

    f = tmp_path / "y.pdf"
    f.write_bytes(b"y")
    info = DocumentInfo(university=University.NUST, level=AcademicLevel.UG, title="T", version_label="v1", source_file="y.pdf")
    chunks = _chunks("nust", "ug", "v1", [f"part {i} of one long paragraph about probation rules" for i in range(5)])
    for c in chunks:
        c.section_label = "Para 1. Long"
    doc, _ = repo.register_document(db, info, f, chunks, 5, "NUST")
    repo.activate_document(db, doc.id)
    db.commit()
    r = HybridRetriever(None, None, build_bm25_index(db), None, Settings(final_top_k=3))
    hits = r.search(db, "probation rules paragraph", universities=["nust"], level="ug", top_k=3, rerank=False)
    out = r.expand_neighbors(db, hits, max_extra=1)
    ids = [h.chunk_id for h in out]
    assert len(ids) == len(set(ids))  # no duplicates
    assert sum("neighbor" in h.scores for h in out) <= 1  # budget honoured
    assert r.expand_neighbors(db, hits, max_extra=0) == hits
