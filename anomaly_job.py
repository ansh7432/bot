"""
Nightly anomaly detection job.
Runs proactive checks and writes alerts to the anomaly_alerts table.
Schedule via APScheduler or a cron trigger.
"""
import uuid

import structlog

import db
import query_templates as qt
from config import settings

log = structlog.get_logger()

# Minimum outstanding AR to flag (configurable per tenant in future)
AR_ALERT_THRESHOLD = 5000.0


def _get_all_tenant_ids() -> list[str]:
    with db.get_conn() as conn:
        from psycopg2.extras import RealDictCursor
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id FROM tenants")
            return [str(r["id"]) for r in cur.fetchall()]


def _save_alert(
    tenant_id: str,
    alert_type: str,
    severity: str,
    title: str,
    detail: str,
    metric_value: float | None = None,
    baseline_value: float | None = None,
    delta_pct: float | None = None,
    period: str | None = None,
) -> None:
    with db.get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO anomaly_alerts
                    (id, tenant_id, alert_type, severity, title, detail,
                     metric_value, baseline_value, delta_pct, period)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(uuid.uuid4()), tenant_id, alert_type, severity,
                    title, detail, metric_value, baseline_value, delta_pct, period,
                ),
            )


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_spend_spikes(tenant_id: str) -> int:
    rows = []
    try:
        with db.get_conn() as conn:
            from psycopg2.extras import RealDictCursor
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(qt.SPEND_SPIKE_CHECK, (tenant_id, tenant_id))
                rows = [dict(r) for r in cur.fetchall()]
    except Exception as e:
        log.warning("spend_spike_query_failed", tenant_id=tenant_id, error=str(e))
        return 0

    for row in rows:
        severity = "critical" if row["z_score"] > 3 else "warning"
        _save_alert(
            tenant_id=tenant_id,
            alert_type="spend_spike",
            severity=severity,
            title=f"Unusual spend: {row['account_name']}",
            detail=(
                f"Spend is {row['delta_pct']}% above 6-month average "
                f"(z-score={row['z_score']}). "
                f"Current: {row['current_spend']}, Avg: {round(row['avg_spend'], 2)}."
            ),
            metric_value=float(row["current_spend"]),
            baseline_value=float(row["avg_spend"]),
            delta_pct=float(row["delta_pct"]),
        )
    return len(rows)


def _check_delayed_collections(tenant_id: str) -> int:
    rows = []
    try:
        with db.get_conn() as conn:
            from psycopg2.extras import RealDictCursor
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(qt.DELAYED_COLLECTIONS_CHECK, (tenant_id, AR_ALERT_THRESHOLD))
                rows = [dict(r) for r in cur.fetchall()]
    except Exception as e:
        log.warning("ar_check_failed", tenant_id=tenant_id, error=str(e))
        return 0

    for row in rows:
        _save_alert(
            tenant_id=tenant_id,
            alert_type="ar_aging",
            severity="warning",
            title=f"Delayed collection: {row['customer_name']}",
            detail=(
                f"{row['overdue_count']} invoice(s) overdue by 30+ days. "
                f"Total at risk: {row['total_at_risk']}."
            ),
            metric_value=float(row["total_at_risk"]),
        )
    return len(rows)


# ---------------------------------------------------------------------------
# Main job entry point
# ---------------------------------------------------------------------------

def run_anomaly_checks() -> dict:
    """Run all checks across all tenants. Returns summary dict."""
    tenant_ids = _get_all_tenant_ids()
    summary = {"tenants": len(tenant_ids), "spend_spikes": 0, "ar_delays": 0}

    for tid in tenant_ids:
        log.info("running_anomaly_checks", tenant_id=tid)
        summary["spend_spikes"] += _check_spend_spikes(tid)
        summary["ar_delays"] += _check_delayed_collections(tid)

    log.info("anomaly_job_complete", **summary)
    return summary


# ---------------------------------------------------------------------------
# APScheduler integration (call from main.py)
# ---------------------------------------------------------------------------

def register_scheduler(app) -> None:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    scheduler = AsyncIOScheduler()
    scheduler.add_job(run_anomaly_checks, "cron", hour=2, minute=0)  # 02:00 UTC nightly
    scheduler.start()
    app.state.scheduler = scheduler
    log.info("anomaly_scheduler_registered")
