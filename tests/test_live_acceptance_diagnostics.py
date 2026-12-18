import json
import tempfile
import unittest
from pathlib import Path

from scripts.live_acceptance import LiveRun, StageTracker


class LiveAcceptanceDiagnosticsTests(unittest.TestCase):
    def test_auth_timeout_records_named_stage_without_exception_secrets(self):
        tracker = StageTracker()
        run = LiveRun({}, Path(tempfile.gettempdir()) / "pursuit-stage-test.json", None, tracker)
        tracker.perform("photographer.hosted_login", 30000, "Hosted UI opens.", lambda: None)
        with self.assertRaises(TimeoutError):
            tracker.perform("photographer.callback_token", 120000,
                "Cognito callback returns an access token.",
                lambda: (_ for _ in ()).throw(TimeoutError("password=never-record-this")), human=True)
        run.save(TimeoutError("password=never-record-this"))
        payload = json.loads(run.report_path.read_text(encoding="utf-8"))
        diagnostic = payload["failure"]["diagnostic"]
        self.assertEqual(diagnostic["stage"], "photographer.callback_token")
        self.assertEqual(diagnostic["exception_category"], "TimeoutError")
        self.assertEqual(diagnostic["timeout_ms"], 120000)
        self.assertTrue(diagnostic["human_interaction_required"])
        self.assertEqual(payload["failure"]["last_completed_stage"], "photographer.hosted_login")
        self.assertNotIn("never-record-this", json.dumps(payload))
        run.report_path.unlink(missing_ok=True)
        run.report_path.with_suffix(".txt").unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
