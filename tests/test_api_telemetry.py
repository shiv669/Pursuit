import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pursuit.api_lambda_handler import _reason_code


class ApiTelemetryTests(unittest.TestCase):
    def test_refusal_categories_are_bounded_and_do_not_echo_details(self):
        self.assertEqual(_reason_code({"reason":"required approvals missing or invalid"}), "APPROVAL_REQUIRED")
        self.assertEqual(_reason_code({"error":"proposal superseded"}), "SUPERSEDED")
        self.assertEqual(_reason_code({"reason":"search exhausted"}), "SEARCH_EXHAUSTED")
        self.assertEqual(_reason_code({"error":"unfamiliar private message"}), "OTHER")
        self.assertIsNone(_reason_code({"status":"ACTIVATED"}))


if __name__ == "__main__":
    unittest.main()
