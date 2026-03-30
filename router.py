"""
Data routing layer.
Step 1: classify intent → metric + filters (NO dates from LLM — computed in Python).
Step 2: route to DB, files, or hybrid.
"""
import json
from datetime import datetime, timedelta

import openai
import structlog

from config import settings
import db
import ingestion
import query_templates as qt

log = structlog.get_logger()
client = openai.OpenAI(api_key=settings.openai_api_key)


# ---------------------------------------------------------------------------
# Date helpers — always computed from real clock, never trusted from LLM
# ---------------------------------------------------------------------------

def _current_month() -> str:
    return datetime.utcnow().strftime("%Y-%m")


def _months_ago(n: int) -> str:
    d = datetime.utcnow() - timedelta(days=n * 30)
    return d.strftime("%Y-%m")


def _resolve_period(intent: dict) -> tuple[str, str]:
    """
    Parse user's time intent (e.g. 'last 3 months', 'Q1', 'this year') into
    real period strings anchored to today.  LLM returns a 'period_hint' like
    '3m', '6m', '12m', 'ytd', or null.  We never trust LLM-generated YYYY-MM.
    """
    hint = intent.get("period_hint") or "6m"
    today = datetime.utcnow()

    if hint == "1m":
        p0 = (today - timedelta(days=30)).strftime("%Y-%m")
    elif hint == "3m":
        p0 = (today - timedelta(days=90)).strftime("%Y-%m")
    elif hint == "12m":
        p0 = (today - timedelta(days=365)).strftime("%Y-%m")
    elif hint == "ytd":
        p0 = today.strftime("%Y-01")
    else:  # default 6m
        p0 = (today - timedelta(days=180)).strftime("%Y-%m")

    p1 = today.strftime("%Y-%m")
    return p0, p1


# ---------------------------------------------------------------------------
# Intent classification — LLM only classifies WHAT, not WHEN
# ---------------------------------------------------------------------------

INTENT_SYSTEM = f"""You are a finance query classifier. Today is {datetime.utcnow().strftime('%Y-%m-%d')}.

Extract structured intent from the user's finance question.
Return ONLY valid JSON with exactly these fields:

{{
  "metric": one of ["revenue","gross_margin","expenses","cash_flow","burn_rate",
                     "ar_aging","top_ar_customers","ap_aging","payroll","payroll_ratio","custom"],
  "period_hint": one of ["1m","3m","6m","12m","ytd"] or null,
  "entity_filter": string or null,
  "customer_filter": string or null,
  "vendor_filter": string or null,
  "data_mode": one of ["db","files","hybrid"],
  "doc_type_hint": string or null,
  "needs_explanation": true or false,
  "limit": integer or null
}}

Rules:
- "ar_aging" = aggregate aging buckets (0-30, 31-60, 61-90, 90+)
- "top_ar_customers" = specific customer names + amounts  [USE THIS when asked: "which customers", "top customers", "customer names"]
- "ap_aging" = vendor aging
- Use "db" for number/KPI/trend questions.
- Use "files" for contracts, notes, policy, narrative documents.
- Use "hybrid" when user asks "why" or needs explanation behind numbers.
- For period_hint: "last month"→"1m", "last quarter/3 months"→"3m",
  "last 6 months" / default→"6m", "last year/12 months"→"12m", "this year/YTD"→"ytd".
- Return ONLY the JSON object, no other text."""


def _classify_intent(question: str) -> dict:
    try:
        response = client.chat.completions.create(
            model=settings.model,
            max_tokens=300,
            messages=[
                {"role": "system", "content": INTENT_SYSTEM},
                {"role": "user", "content": question},
            ],
            response_format={"type": "json_object"},
        )
        return json.loads(response.choices[0].message.content or "{}")
    except Exception as e:
        log.warning("intent_classification_failed", error=str(e))
        return {}


# ---------------------------------------------------------------------------
# DB data retrieval
# ---------------------------------------------------------------------------

def _fetch_db_data(intent: dict, tenant_id: str) -> list[dict]:
    metric = intent.get("metric", "custom")
    p0, p1 = _resolve_period(intent)

    log.info("db_fetch", metric=metric, period_start=p0, period_end=p1)

    try:
        if metric == "revenue":
            return db.fetch_all(qt.REVENUE_BY_PERIOD, (p0, p1), tenant_id)

        elif metric == "gross_margin":
            with db.get_conn() as conn:
                from psycopg2.extras import RealDictCursor
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(qt.GROSS_MARGIN_BY_PERIOD,
                                (tenant_id, p0, p1, tenant_id, p0, p1))
                    return [dict(r) for r in cur.fetchall()]

        elif metric == "expenses":
            return db.fetch_all(qt.EXPENSE_BY_CATEGORY, (p0, p1), tenant_id)

        elif metric == "cash_flow":
            return db.fetch_all(qt.CASH_BALANCE_TREND, (f"{p0}-01", f"{p1}-28"), tenant_id)

        elif metric == "burn_rate":
            return db.fetch_all(qt.BURN_RATE, (), tenant_id)

        elif metric == "ar_aging":
            return db.fetch_all(qt.AR_AGING, (f"{p0}-01",), tenant_id)

        elif metric == "top_ar_customers":
            # Fetch top overdue customers (limit 10)
            return db.fetch_all(qt.TOP_OVERDUE_CUSTOMERS, (10,), tenant_id)

        elif metric == "ap_aging":
            return db.fetch_all(qt.AP_AGING, (f"{p0}-01",), tenant_id)

        elif metric == "payroll":
            return db.fetch_all(qt.PAYROLL_TREND, (p0, p1), tenant_id)

        elif metric == "payroll_ratio":
            with db.get_conn() as conn:
                from psycopg2.extras import RealDictCursor
                with conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute(qt.PAYROLL_TO_REVENUE_RATIO,
                                (tenant_id, p0, p1, tenant_id, p0, p1))
                    return [dict(r) for r in cur.fetchall()]

        else:
            # custom: try a broad GL sweep
            return db.fetch_all(qt.REVENUE_BY_PERIOD, (p0, p1), tenant_id)

    except Exception as e:
        log.warning("db_fetch_failed", metric=metric, error=str(e))
        return []


# ---------------------------------------------------------------------------
# Retrieval orchestrator
# ---------------------------------------------------------------------------

def retrieve(question: str, tenant_id: str) -> dict:
    intent = _classify_intent(question)
    log.info("intent_classified", tenant_id=tenant_id, intent=intent)

    mode = intent.get("data_mode", "db")
    db_rows: list[dict] = []
    doc_chunks: list[dict] = []

    if mode in ("db", "hybrid"):
        db_rows = _fetch_db_data(intent, tenant_id)
        if not db_rows:
            mode = "hybrid"
            log.info("db_empty_fallback_to_files", tenant_id=tenant_id)

    if mode in ("files", "hybrid"):
        try:
            doc_chunks = ingestion.search_documents(
                tenant_id=tenant_id,
                query=question,
                doc_type=intent.get("doc_type_hint"),
            )
        except Exception as e:
            log.warning("file_search_failed", error=str(e))
            doc_chunks = []

    return {
        "intent": intent,
        "data_mode": mode,
        "db_rows": db_rows,
        "doc_chunks": doc_chunks,
    }
