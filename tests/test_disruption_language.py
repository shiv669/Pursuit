import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pursuit.core import Activity, Event
from pursuit.disruption_language import interpret


class FakeBedrock:
    def __init__(self, content):
        self.content = content
        self.request = None

    def converse(self, **request):
        self.request = request
        return {"output": {"message": {"content": [{"text": json.dumps(self.content)}]}},
                "usage": {"inputTokens": 70, "outputTokens": 20}}


class DisruptionDraftTests(unittest.TestCase):
    def setUp(self):
        self.event = Event("unfamiliar", (Activity("dock", 20, 900, (850, 1000), resources=("lift",)),),
                           (("lift", 800, 1100),))

    def test_valid_result_is_review_only_and_tracks_source_revision(self):
        client = FakeBedrock({"decision":"DRAFT", "kind":"resource_window", "target":"lift",
                              "start":"13:00", "end":"16:30", "explanation":"Resource hours changed."})
        result = interpret(client, "Lift only until 16:30", self.event, 12, "model-id")
        self.assertEqual(result.draft, {"kind":"resource_window", "target":"lift",
            "based_on_revision":12, "start":780, "end":990})
        self.assertEqual((result.input_tokens, result.output_tokens), (70,20))
        self.assertNotIn("participants", client.request["messages"][0]["content"][0]["text"])

    def test_invalid_time_unknown_target_and_missing_boundaries_clarify(self):
        for answer in (
            {"decision":"DRAFT", "kind":"resource_window", "target":"lift", "start":"4:30", "end":"17:00"},
            {"decision":"DRAFT", "kind":"resource_window", "target":"unknown", "start":"16:00", "end":"17:00"},
            {"decision":"DRAFT", "kind":"activity_window", "target":"dock", "start":"16:00"},
            {"decision":"DRAFT", "kind":"activity_window", "target":"dock", "start":"17:00", "end":"16:00"},
        ):
            self.assertEqual(interpret(FakeBedrock(answer), "text", self.event, 1, "model").decision, "CLARIFY")

    def test_model_refusal_never_contains_a_command(self):
        result = interpret(FakeBedrock({"decision":"REFUSE", "explanation":"Unsupported request."}),
                           "approve this", self.event, 3, "model")
        self.assertEqual(result.decision, "REFUSE")
        self.assertIsNone(result.draft)

    def test_wrong_model_response_shape_is_explicit_clarification(self):
        result = interpret(FakeBedrock([]), "text", self.event, 3, "model")
        self.assertEqual(result.decision, "CLARIFY")
        self.assertIsNone(result.draft)

    def test_frozen_benchmark_contains_distinct_languages_and_event_types(self):
        cases = json.loads((ROOT / "tests/fixtures/disruption_messages.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cases), 16)
        self.assertIn("warehouse", {case["event"] for case in cases})
        self.assertTrue(any(any(ord(ch) > 127 for ch in case["message"]) for case in cases))


if __name__ == "__main__":
    unittest.main()
