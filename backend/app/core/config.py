"""Application settings, loaded from environment variables / .env (never hardcoded)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


# Project-root .env, found regardless of the working directory.
_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    app_env: str = "development"
    data_dir: Path = Path("backend/data")

    database_url: str = ""

    # Vector DB
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "handbook_chunks"

    # Retrieval models and parameters
    # "huggingface" = BAAI/bge-small-en-v1.5 via ONNX (no PyTorch); "gemini" = Gemini Embedding API;
    # "none" = keyword (BM25) only. DeepSeek has no embeddings endpoint (/embeddings returns 404).
    embedding_provider: str = "huggingface"  # EMBEDDING_PROVIDER
    embedding_model: str = "BAAI/bge-small-en-v1.5"  # EMBEDDING_MODEL (must match the provider)
    embedding_dim: int = 384  # EMBEDDING_DIM (used by the gemini provider; HF reports its own)
    reranker_backend: str = "none"  # "none" | "deepseek" (RERANKER_BACKEND)
    reranker_model: str = ""  # empty -> use DEEPSEEK_MODEL
    dense_top_n: int = 30
    bm25_top_n: int = 30
    rerank_top_n: int = 20
    final_top_k: int = 6
    rrf_k: int = 60

    # LLM: DeepSeek (OpenAI-compatible). The key comes from .env, never from code or the frontend.
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-flash"
    deepseek_base_url: str = "https://api.deepseek.com"

    # Embeddings provider key. DeepSeek has no embeddings endpoint, so this stays a separate key
    # until the embedding provider decision is made (see README / phase notes).
    gemini_api_key: str = ""

    # Answering
    min_relevance: float = 0.3  # reranker score (0-1) below which a passage is not used as evidence
    history_messages: int = 6  # prior chat messages considered for follow-up questions
    neighbor_chunks: int = 3  # max extra same-paragraph continuation chunks added per scope (0 = off)
    max_question_chars: int = 500
    answer_max_tokens: int = 1200
    cors_origins: str = "http://localhost:5180,http://127.0.0.1:5180"  # comma-separated; the React dev server
    rate_limit_per_minute: int = 20  # per client IP on the public chat endpoint

    # Chunking
    chunk_max_words: int = 300
    chunk_min_words: int = 60

    # OCR fallback (dormant: current handbooks have a text layer)
    ocr_enabled: bool = False  # off by default: handbooks are digital PDFs
    tesseract_path: str = ""
    ocr_language: str = "eng"
    ocr_min_chars: int = 50  # pages with fewer extracted chars are OCR candidates


@lru_cache
def get_settings() -> Settings:
    return Settings()
