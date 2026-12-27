import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app.ai.symbolic_math import SymbolicTimeoutError, execute_symbolic_math_safe
from app.api.ai import set_task_status
from app.database import Base, configure_sqlite_connection
from app.models.agent_task_event import AgentTaskEvent
from app.models.ai_task_status import AITaskStatus
from app.models.question_sample import QuestionSample


class P0HardeningTests(unittest.TestCase):
    def test_file_sqlite_enables_wal_and_busy_timeout(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = Path(tmpdir) / "wal_check.db"
            eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
            event.listen(eng, "connect", configure_sqlite_connection)
            try:
                with eng.connect() as conn:
                    mode = conn.execute(text("PRAGMA journal_mode")).scalar()
                    timeout = conn.execute(text("PRAGMA busy_timeout")).scalar()
                    self.assertEqual(str(mode).lower(), "wal")
                    self.assertGreaterEqual(int(timeout), 5000)
            finally:
                eng.dispose()

    def test_set_task_status_deduplicates_consecutive_identical_events(self):
        eng = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(eng)
        db = sessionmaker(bind=eng)()
        try:
            set_task_status("dedup-1", "queued", "准备问答", db=db, question="q")
            set_task_status("dedup-1", "queued", "准备问答", db=db, question="q")
            set_task_status("dedup-1", "succeeded", "缓存命中", db=db, question="q", record_event=False)
            events = db.query(AgentTaskEvent).filter_by(request_id="dedup-1").all()
            self.assertEqual(len(events), 1)
            self.assertEqual(db.query(AITaskStatus).filter_by(request_id="dedup-1").one().stage, "缓存命中")
        finally:
            db.close()
            eng.dispose()

    def test_symbolic_safe_worker_and_timeout(self):
        with patch.dict(os.environ, {"MATH_AGENT_SYMPY_INPROCESS": "0"}, clear=False):
            res = execute_symbolic_math_safe("symbolic_differentiate", {"expression": "x^3 + 2*x"}, timeout_seconds=8.0)
            self.assertEqual(res["derivative"], "3*x**2 + 2")
            # Second call hits LRU cache
            cached = execute_symbolic_math_safe("symbolic_differentiate", {"expression": "x^3 + 2*x"}, timeout_seconds=8.0)
            self.assertEqual(cached["derivative"], "3*x**2 + 2")

    def test_symbolic_endpoint_returns_408_on_timeout(self):
        from app.main import app

        client = TestClient(app)
        with patch("app.api.ai_tools.execute_symbolic_math_safe", side_effect=SymbolicTimeoutError("符号计算超过 8 秒")):
            resp = client.post("/ai/tools/symbolic", json={"operation": "limit", "expression": "sin(x)/x", "point": "0"})
        self.assertEqual(resp.status_code, 408)

    def test_storage_stats_and_cleanup_telemetry(self):
        from datetime import timedelta
        from app.core.time_utils import utcnow_naive
        from app.database import SessionLocal
        from app.main import app

        db = SessionLocal()
        old_dt = utcnow_naive() - timedelta(days=45)
        try:
            db.add(AITaskStatus(request_id="active-old-1", question="q", goal="q", status="running", stage="run", updated_at=old_dt))
            db.add(AITaskStatus(request_id="done-old-1", question="q", goal="q", status="succeeded", stage="ok", updated_at=old_dt))
            db.add(AgentTaskEvent(request_id="active-old-1", status="running", stage="run", created_at=old_dt))
            db.add(AgentTaskEvent(request_id="done-old-1", status="succeeded", stage="ok", created_at=old_dt))
            db.add(QuestionSample(question_hash="oldhash1", question_length=5, source="ask", created_at=old_dt))
            db.commit()
        finally:
            db.close()

        client = TestClient(app)
        stats = client.get("/maintenance/storage-stats")
        self.assertEqual(stats.status_code, 200)
        self.assertIn("agent_task_events", stats.json()["tables"])

        cleaned = client.post("/maintenance/cleanup-telemetry", json={"older_than_days": 30, "vacuum": False})
        self.assertEqual(cleaned.status_code, 200)
        body = cleaned.json()
        self.assertGreaterEqual(body["deleted_events"], 1)
        self.assertGreaterEqual(body["deleted_samples"], 1)

        db = SessionLocal()
        try:
            # Active task event MUST be preserved
            self.assertEqual(db.query(AgentTaskEvent).filter_by(request_id="active-old-1").count(), 1)
            self.assertEqual(db.query(AgentTaskEvent).filter_by(request_id="done-old-1").count(), 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
