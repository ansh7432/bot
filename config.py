"""Central configuration — all secrets via environment variables."""
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # OpenAI
    openai_api_key: str = ""

    # Anthropic (optional — used if openai_api_key is blank)
    anthropic_api_key: str = ""

    # PostgreSQL — defaults match local dev setup
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "finance_bot"
    db_user: str = "ishaan743"   # local Homebrew postgres user (no password)
    db_password: str = ""

    # Auth
    jwt_secret: str = "dev-secret-change-in-production-min-32-chars!!"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24

    # Document storage
    docs_base_path: str = "/tmp/finance_docs"
    max_upload_mb: int = 50

    # RAG / chunking
    chunk_size: int = 800
    chunk_overlap: int = 100
    top_k_chunks: int = 8

    # LLM
    model: str = "gpt-4o"          # OpenAI model (swap to claude-opus-4-6 if using Anthropic)
    max_tokens: int = 4096

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
