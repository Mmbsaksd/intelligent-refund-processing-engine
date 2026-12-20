import hashlib
import json
from datetime import datetime, timezone
from typing import Any


class AuditService:
    @staticmethod
    def get_case_events(case_id: str) -> list[dict[str, Any]]:
        from db.connection import get_db_connection

        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE case_id = ? ORDER BY event_id",
                (case_id,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    @staticmethod
    def append_event(
        conn,
        case_id: str,
        actor: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        cursor = conn.cursor()
        previous = cursor.execute(
            "SELECT event_hash FROM audit_events WHERE case_id = ? ORDER BY event_id DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        timestamp = datetime.now(timezone.utc).isoformat()
        prev_hash = previous["event_hash"] if previous else None
        event = {
            "case_id": case_id,
            "timestamp": timestamp,
            "actor": actor,
            "event_type": event_type,
            "payload": payload,
            "prev_hash": prev_hash,
        }
        event_hash = hashlib.sha256(
            json.dumps(event, sort_keys=True, default=str).encode()
        ).hexdigest()
        cursor.execute(
            """
            INSERT INTO audit_events
                (case_id, timestamp, actor, event_type, payload_json, prev_hash, event_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_id, timestamp, actor, event_type,
                json.dumps(payload, sort_keys=True, default=str),
                prev_hash, event_hash,
            ),
        )

    @staticmethod
    def verify_events(events: list[dict[str, Any]]) -> bool:
        previous_hash = None
        for event in events:
            if event["prev_hash"] != previous_hash:
                return False
            payload = json.loads(event["payload_json"])
            content = {
                "case_id": event["case_id"],
                "timestamp": event["timestamp"],
                "actor": event["actor"],
                "event_type": event["event_type"],
                "payload": payload,
                "prev_hash": previous_hash,
            }
            expected_hash = hashlib.sha256(
                json.dumps(content, sort_keys=True, default=str).encode()
            ).hexdigest()
            if event["event_hash"] != expected_hash:
                return False
            previous_hash = event["event_hash"]
        return True
