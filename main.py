"""
Finance Chatbot — FastAPI application.

Endpoints:
  POST /chat                — conversational endpoint (streaming or sync)
  POST /ingest-db           — trigger DB data re-sync (placeholder)
  POST /ingest-directory    — ingest all docs from a directory path
  GET  /alerts              — fetch anomaly alerts for tenant
  POST /token               — issue JWT (dev/test only)
  GET  /health              — health check
"""
import json
import os
import time
import uuid
from pathlib import Path

import psycopg2.extras
import structlog
import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import db
import ingestion
import llm
import router as rt
from anomaly_job import register_scheduler
from auth import TokenData, create_access_token, get_current_user

log = structlog.get_logger()

app = FastAPI(title="Finance Chatbot", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Startup / shutdown
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def startup():
    db.init_pool()
    register_scheduler(app)
    log.info("finance_bot_started")


@app.on_event("shutdown")
async def shutdown():
    db.close_pool()


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    question: str
    session_id: str | None = None
    stream: bool = True


class IngestDirectoryRequest(BaseModel):
    directory_path: str
    doc_type: str = "other"
    period: str | None = None
    entity_name: str | None = None


class TokenRequest(BaseModel):
    tenant_id: str
    user_id: str
    dev_secret: str


# ---------------------------------------------------------------------------
# /token  (dev only)
# ---------------------------------------------------------------------------

@app.post("/token")
def issue_token(req: TokenRequest):
    if req.dev_secret != os.environ.get("DEV_TOKEN_SECRET", "changeme"):
        raise HTTPException(status_code=403, detail="Invalid dev secret")
    token = create_access_token(req.tenant_id, req.user_id)
    return {"access_token": token, "token_type": "bearer"}


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------

def _get_or_create_session(tenant_id: str, user_id: str, session_id: str | None) -> str:
    if session_id:
        with db.get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "SELECT id FROM chat_sessions WHERE id=%s AND tenant_id=%s",
                    (session_id, tenant_id),
                )
                row = cur.fetchone()
        if row:
            return session_id

    sid = str(uuid.uuid4())
    db.execute(
        "INSERT INTO chat_sessions (id, tenant_id, user_id) VALUES (%s, %s, %s)",
        (sid, tenant_id, user_id),
    )
    return sid


def _load_history(session_id: str, tenant_id: str) -> list[dict]:
    with db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT role, content FROM chat_messages
                WHERE session_id=%s AND tenant_id=%s
                ORDER BY created_at
                LIMIT 20
                """,
                (session_id, tenant_id),
            )
            return [{"role": r["role"], "content": r["content"]} for r in cur.fetchall()]


def _save_messages(
    session_id: str, tenant_id: str,
    question: str, answer: str,
    data_mode: str, sources: list, latency_ms: int,
) -> None:
    db.execute(
        """
        INSERT INTO chat_messages
            (id, session_id, tenant_id, role, content, sources, data_mode, latency_ms)
        VALUES (%s, %s, %s, 'user', %s, NULL, %s, NULL)
        """,
        (str(uuid.uuid4()), session_id, tenant_id, question, data_mode),
    )
    db.execute(
        """
        INSERT INTO chat_messages
            (id, session_id, tenant_id, role, content, sources, data_mode, latency_ms)
        VALUES (%s, %s, %s, 'assistant', %s, %s::jsonb, %s, %s)
        """,
        (str(uuid.uuid4()), session_id, tenant_id, answer,
         json.dumps(sources), data_mode, latency_ms),
    )


# ---------------------------------------------------------------------------
# /chat
# ---------------------------------------------------------------------------

@app.post("/chat")
async def chat(req: ChatRequest, user: TokenData = Depends(get_current_user)):
    t0 = time.time()
    session_id = _get_or_create_session(user.tenant_id, user.user_id, req.session_id)
    history = _load_history(session_id, user.tenant_id)
    evidence = rt.retrieve(req.question, user.tenant_id)
    data_mode = evidence["data_mode"]

    if req.stream:
        async def _stream():
            tokens = []
            for token in llm.generate_answer(req.question, evidence, history):
                tokens.append(token)
                yield token
            answer = "".join(tokens)
            sources = [c.get("file_name") for c in evidence.get("doc_chunks", [])]
            _save_messages(session_id, user.tenant_id, req.question,
                           answer, data_mode, sources, int((time.time() - t0) * 1000))

        return StreamingResponse(_stream(), media_type="text/plain",
                                 headers={"X-Session-Id": session_id})

    answer = llm.generate_answer_sync(req.question, evidence, history)
    latency_ms = int((time.time() - t0) * 1000)
    sources = [c.get("file_name") for c in evidence.get("doc_chunks", [])]
    _save_messages(session_id, user.tenant_id, req.question,
                   answer, data_mode, sources, latency_ms)
    return {
        "answer": answer,
        "session_id": session_id,
        "data_mode": data_mode,
        "sources": sources,
        "latency_ms": latency_ms,
    }


# ---------------------------------------------------------------------------
# /ingest-directory
# ---------------------------------------------------------------------------

SUPPORTED_EXTENSIONS = {".pdf", ".csv", ".xlsx", ".xls", ".txt", ".json"}


@app.post("/ingest-directory")
def ingest_directory(req: IngestDirectoryRequest, user: TokenData = Depends(get_current_user)):
    base = Path(req.directory_path)
    if not base.exists() or not base.is_dir():
        raise HTTPException(status_code=400, detail="Directory not found")

    results: dict = {"queued": 0, "skipped": 0, "errors": []}
    for fpath in base.rglob("*"):
        if fpath.suffix.lower() not in SUPPORTED_EXTENSIONS:
            results["skipped"] += 1
            continue
        try:
            ingestion.ingest_document(
                tenant_id=user.tenant_id,
                file_path=str(fpath),
                doc_type=req.doc_type,
                period=req.period,
                entity_name=req.entity_name,
            )
            results["queued"] += 1
        except Exception as e:
            results["errors"].append({"file": fpath.name, "error": str(e)})

    return results


# ---------------------------------------------------------------------------
# /ingest-db
# ---------------------------------------------------------------------------

@app.post("/ingest-db")
def ingest_db(_: TokenData = Depends(get_current_user)):
    return {"status": "ok", "message": "DB sync triggered (integrate your ETL here)"}


# ---------------------------------------------------------------------------
# /alerts
# ---------------------------------------------------------------------------

@app.get("/alerts")
def get_alerts(resolved: bool = False, user: TokenData = Depends(get_current_user)):
    with db.get_conn() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, alert_type, severity, title, detail,
                       metric_value, baseline_value, delta_pct, period, created_at
                FROM anomaly_alerts
                WHERE tenant_id = %s
                  AND is_resolved = %s
                ORDER BY created_at DESC
                LIMIT 50
                """,
                (user.tenant_id, resolved),
            )
            rows = [dict(r) for r in cur.fetchall()]
    return {"alerts": rows, "count": len(rows)}


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------

@app.get("/health")
def health():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
