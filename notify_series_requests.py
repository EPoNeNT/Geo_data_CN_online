#!/usr/bin/env python3
"""Send administrator and applicant notifications for series change requests."""

import argparse
import smtplib
from email.message import EmailMessage

from runtime_utils import connect_postgres, require_env


def get_unnotified_requests(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT r.id, r.status, r.actor, r.target_series, r.target_city,
                   r.proposed_series, r.proposed_city, r.note,
                   COUNT(i.id) AS item_count
            FROM series_change_requests r
            LEFT JOIN series_change_request_items i ON i.request_id = r.id
            WHERE r.notified = FALSE
            GROUP BY r.id
            ORDER BY r.id
            """
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def mark_notified(conn, ids: list[int]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE series_change_requests SET notified = TRUE WHERE id = ANY(%s)",
            (ids,),
        )
    conn.commit()


def ensure_decision_notification_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            ALTER TABLE series_change_requests
            ADD COLUMN IF NOT EXISTS decision_notified_at TIMESTAMPTZ NULL
            """
        )
    conn.commit()


def get_pending_decision_notification(conn, request_id: int) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, status, contact_email, target_series, target_city,
                   proposed_series, proposed_city, review_note
            FROM series_change_requests
            WHERE id = %s
              AND status IN ('applied', 'rejected')
              AND NULLIF(TRIM(contact_email), '') IS NOT NULL
              AND decision_notified_at IS NULL
            """,
            (request_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))


def mark_decision_notified(conn, request_id: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE series_change_requests
            SET decision_notified_at = NOW()
            WHERE id = %s
              AND decision_notified_at IS NULL
            """,
            (request_id,),
        )
    conn.commit()


def build_email_body(requests: list[dict]) -> str:
    if not requests:
        return ""
    lines = [f"共 {len(requests)} 条新的系列修改请求:\n"]
    for r in requests:
        lines.append(f"--- 请求 #{r['id']} ---")
        lines.append(f"  提交者: {r['actor']}")
        lines.append(f"  状态:   {r['status']}")
        lines.append(f"  目标:   {r['target_series']} ({r['target_city']})")
        if r['proposed_series']:
            lines.append(f"  提议:   {r['proposed_series']} ({r['proposed_city']})")
        if r['note']:
            lines.append(f"  备注:   {r['note']}")
        lines.append(f"  涉及:   {r['item_count']} 个缓存")
        lines.append("")
    return "\n".join(lines)


def build_decision_email_body(request: dict) -> str:
    decision = "已通过" if request["status"] == "applied" else "未通过"
    series_name = request["proposed_series"] or request["target_series"]
    city = request["proposed_city"] or request["target_city"]
    lines = [
        "您好：",
        "",
        f"您提交的系列申请（编号 #{request['id']}）已审核{decision}。",
        f"系列：{series_name}（{city}）",
    ]
    if request["status"] == "rejected" and request["review_note"]:
        lines.append(f"审核说明：{request['review_note']}")
    lines.extend(["", "此邮件由 Geodataing 系列审核后台自动发送，请勿直接回复。"])
    return "\n".join(lines)


def build_decision_message(request: dict) -> EmailMessage:
    decision = "已通过" if request["status"] == "applied" else "未通过"
    message = EmailMessage()
    message.set_content(build_decision_email_body(request))
    message["Subject"] = f"[Geodataing] 系列申请{decision}"
    message["From"] = require_env("NOTIFY_SENDER")
    message["To"] = request["contact_email"]
    return message


def notify_pending(conn, request_id: int | None) -> None:
    """Serialize matching runs until the notification mark is committed."""
    # Use a separate statement so the following read sees the previous
    # sender's commit after waiting for its transaction lock.
    key = "admin" if request_id is None else f"decision:{request_id}"
    with conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '90s'")
        cur.execute(
            "SELECT pg_advisory_xact_lock(hashtext('series-notify'), hashtext(%s))",
            (key,),
        )

    if request_id is not None:
        request = get_pending_decision_notification(conn, request_id)
        if request is None:
            print(f"No decision notification to send for request {request_id}")
            return
        message = build_decision_message(request)
    else:
        requests = get_unnotified_requests(conn)
        if not requests:
            print("No new requests to notify")
            return
        message = EmailMessage()
        message.set_content(build_email_body(requests))
        message["Subject"] = f"[Geo-data] {len(requests)} 条新的系列修改请求"
        message["From"] = require_env("NOTIFY_SENDER")
        message["To"] = require_env("NOTIFY_RECEIVER")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(require_env("NOTIFY_SENDER"), require_env("NOTIFY_PASSWORD"))
        smtp.send_message(message)
        # Record acceptance before SMTP shutdown, which may itself time out.
        if request_id is not None:
            mark_decision_notified(conn, request_id)
            print(f"Decision email sent for request {request_id}")
        else:
            mark_notified(conn, [row["id"] for row in requests])
            print(f"Email sent for {len(requests)} requests")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--decision-request-id", type=int)
    return parser.parse_args()


def main():
    args = parse_args()
    request_id = args.decision_request_id
    if request_id is not None and request_id < 1:
        raise ValueError("decision request id must be positive")
    for name in ("NOTIFY_SENDER", "NOTIFY_PASSWORD", "NOTIFY_RECEIVER"):
        require_env(name)
    conn = connect_postgres(require_env("DATABASE_URL"), connect_timeout=10)
    try:
        if request_id is not None:
            ensure_decision_notification_schema(conn)
        conn.set_session(isolation_level="READ COMMITTED", autocommit=False)
        notify_pending(conn, request_id)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
