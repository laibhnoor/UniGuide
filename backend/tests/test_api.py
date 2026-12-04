import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.ratelimit import RateLimiter
from app.core.config import Settings
from app.db.models import Base
from app.db.session import get_db
from app.main import create_app
from app.rag.service import RagService
from app.retrieval.indexing import build_bm25_index
from app.retrieval.retriever import HybridRetriever
from tests.test_retrieval import LengthReranker, _register
from tests.test_service import ATT, HOSTEL, PROB, ScriptedLLM, good


@pytest.fixture
def env(tmp_path):
    # StaticPool + check_same_thread=False: FastAPI runs sync endpoints in worker threads.
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        _register(db, tmp_path, "nust", "ug", "Fall 2026 entry", [PROB, ATT, HOSTEL])
        bm25 = build_bm25_index(db)
    yield engine, bm25
    engine.dispose()


def make_client(env, llm, **settings):
    engine, bm25 = env
    s = Settings(min_relevance=0.3, final_top_k=4, max_question_chars=120, **settings)
    svc = RagService(HybridRetriever(None, None, bm25, LengthReranker(), s), llm, s)
    app = create_app(service=svc, settings=s)

    def override():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = override
    return TestClient(app), app


GOOD = good("Probation applies below a 2.00 CGPA [1].", (1, "CGPA is less than 2.00"))
BODY = {"question": "when is a student placed on probation", "universities": ["nust"], "level": "ug"}


def test_chat_returns_answer_citations_and_session(env):
    client, _ = make_client(env, ScriptedLLM([GOOD]))
    r = client.post("/api/chat", json=BODY)
    assert r.status_code == 200
    j = r.json()
    assert j["abstained"] is False and "[1]" in j["answer"] and j["session_id"] and j["message_id"]
    c = j["citations"][0]
    assert c["university"] == "nust" and c["version"] == "Fall 2026 entry" and c["pages"] == "6" and c["section"] == "Para 1"
    assert set(c) >= {"number", "chunk_id", "document", "chapter", "pdf_pages", "quotes", "excerpt"}


def test_abstention_is_a_normal_200_response(env):
    client, _ = make_client(env, ScriptedLLM([]))
    r = client.post("/api/chat", json={"question": "weather forecast tomorrow", "universities": ["nust"]})
    assert r.status_code == 200 and r.json()["abstained"] is True and r.json()["citations"] == []


@pytest.mark.parametrize(
    "body",
    [{"question": ""}, {"question": "q", "level": "phd"}, {"question": "q" * 2001}, {}, {"question": "ok", "universities": "nust"}],
)
def test_bad_requests_are_rejected_with_422(env, body):
    client, _ = make_client(env, ScriptedLLM([]))
    assert client.post("/api/chat", json=body).status_code == 422


def test_question_longer_than_configured_limit_is_422_with_message(env):
    client, _ = make_client(env, ScriptedLLM([]))
    r = client.post("/api/chat", json={"question": "x" * 121})
    assert r.status_code == 422 and "too long" in r.json()["detail"]


def test_rate_limit_returns_429(env):
    client, _ = make_client(env, ScriptedLLM([]), rate_limit_per_minute=3)
    codes = [client.post("/api/chat", json={"question": "weather forecast"}).status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]


def test_internal_errors_do_not_leak_details_or_keys(env):
    class Boom(ScriptedLLM):
        def complete(self, system, user, **kw):
            raise RuntimeError("secret sk-LEAKED-KEY and /internal/path")

    client, _ = make_client(env, Boom())
    r = client.post("/api/chat", json=BODY)
    assert r.status_code == 500
    assert "sk-" not in r.text and "internal" not in r.text and "LEAKED" not in r.text


def test_feedback_only_on_assistant_messages(env):
    client, _ = make_client(env, ScriptedLLM([GOOD]))
    j = client.post("/api/chat", json=BODY).json()
    ok = client.post("/api/feedback", json={"message_id": j["message_id"], "rating": 1, "comment": "helpful"})
    assert ok.status_code == 201 and ok.json()["id"]
    assert client.post("/api/feedback", json={"message_id": j["message_id"] - 1, "rating": 1}).status_code == 404  # user msg
    assert client.post("/api/feedback", json={"message_id": 99999, "rating": 1}).status_code == 404
    assert client.post("/api/feedback", json={"message_id": j["message_id"], "rating": 5}).status_code == 422
    assert client.post("/api/feedback", json={"message_id": j["message_id"], "rating": 1, "comment": "x" * 1001}).status_code == 422


def test_sources_lists_active_handbooks_only(env):
    client, _ = make_client(env, ScriptedLLM([]))
    (s,) = client.get("/api/sources").json()
    assert s["university"] == "nust" and s["level"] == "ug" and s["version"] == "Fall 2026 entry" and s["effective_date"] is None


def test_health_and_cors(env):
    client, _ = make_client(env, ScriptedLLM([]), cors_origins="http://localhost:5173")
    assert client.get("/api/health").json() == {"status": "ok"}
    allowed = client.options("/api/chat", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"
    denied = client.options("/api/chat", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in denied.headers


def test_rate_limiter_window_slides():
    t = [0.0]
    rl = RateLimiter(2, clock=lambda: t[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    assert rl.allow("b")  # per-client
    t[0] = 61.0
    assert rl.allow("a")  # window passed
    assert RateLimiter(0).allow("x")  # 0 disables
