import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import os

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pursuit import core, recovery
from pursuit.api import _search_bound
from pursuit.commands import CommandProcessor, MAX_SEARCH_BOUND
from pursuit.repository import InMemoryRepository
from pursuit.repository import encode
from pursuit import lambda_handler


class SearchBoundTests(unittest.TestCase):
    def test_api_accepts_only_integer_search_bound_in_range(self):
        self.assertEqual(_search_bound({}), 20000)
        self.assertEqual(_search_bound({"search_bound":40000}), 40000)
        for value in ("many", -1, 40001, 10.5, True, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "search_bound"):
                _search_bound({"search_bound":value})

    def setUp(self):
        self.processor = CommandProcessor(InMemoryRepository())
        event = core.Event("bound", (core.Activity("arrival", 10, 600, (590, 620)),))
        self.processor.execute("bound-event", "create", {
            "type": "create_event", "event": event, "participants": {"arrival": "driver"}})

    def test_ordinary_bound_reaches_solver(self):
        from pursuit.recovery import RecoveryStore
        original_search = RecoveryStore.search
        with patch("pursuit.recovery.RecoveryStore.search", autospec=True,
                   side_effect=lambda store, bound: original_search(store, bound)) as search:
            result = self.processor.execute("bound-event", "ordinary", {
                "type": "generate_proposal", "proposal_id": "ordinary-proposal",
                "search_bound": 20000, "approval_ttl_seconds": 3600})
        self.assertEqual(result["status"], "PROPOSED")
        self.assertEqual(search.call_args.args[1], 20000)

    def test_command_processor_default_bound_reaches_solver(self):
        from pursuit.recovery import RecoveryStore
        original_search = RecoveryStore.search
        with patch("pursuit.recovery.RecoveryStore.search", autospec=True,
                   side_effect=lambda store, bound: original_search(store, bound)) as search:
            result = self.processor.execute("bound-event", "default", {
                "type": "generate_proposal", "proposal_id": "default-proposal",
                "approval_ttl_seconds": 3600})
        self.assertEqual(result["status"], "PROPOSED")
        self.assertEqual(search.call_args.args[1], 20000)

    def test_invalid_negative_and_excessive_bounds_are_refused_before_search(self):
        before = self.processor.read("bound-event")
        cases = (("invalid", "many"), ("negative", -1), ("zero", 0),
                 ("excessive", MAX_SEARCH_BOUND + 1), ("fraction", 10.5),
                 ("boolean", True), ("null", None))
        for suffix, value in cases:
            with self.subTest(value=value), patch("pursuit.recovery.RecoveryStore.search") as search:
                result = self.processor.execute("bound-event", suffix, {
                    "type": "generate_proposal", "proposal_id": suffix,
                    "search_bound": value, "approval_ttl_seconds": 3600})
                self.assertEqual(result["status"], "REJECTED")
                self.assertIn("search_bound", result["reason"])
                search.assert_not_called()
                after = self.processor.read("bound-event")
                self.assertEqual(after["revision"], before["revision"])
                self.assertEqual(after["accepted_plan"], before["accepted_plan"])
                self.assertEqual(after["proposals"], before["proposals"])

    def test_consent_flag_does_not_bypass_explicit_change_approval(self):
        event = core.Event("consent", (
            core.Activity("arrival", 10, 600, (600, 630)),
            core.Activity("photos", 10, 610, (610, 650), deps=("arrival",),
                          consent_to_move=False, change_prohibited=False),
        ))
        processor = CommandProcessor(InMemoryRepository())
        processor.execute("consent-event", "create", {"type":"create_event", "event":event,
            "participants":{"arrival":"shuttle", "photos":"photographer"}})
        processor.execute("consent-event", "disruption", {"type":"record_disruption",
            "disruption":recovery.ObservedDisruption("delay", "observed:arrival", 2,
                ("arrival", "photos"), actual_start=615, commitment_id="arrival")})
        result = processor.execute("consent-event", "proposal", {"type":"generate_proposal",
            "proposal_id":"p1", "search_bound":1000, "approval_ttl_seconds":3600})
        state = processor.read("consent-event")
        proposal = next(p for p in state["proposals"] if p.proposal_id == "p1")
        photo = next(change for change in proposal.changes if change.commitment_id == "photos")
        self.assertNotEqual(photo.before_start, photo.after_start)
        self.assertIn("photographer", [r.participant for r in proposal.requirements])
        refused = processor.execute("consent-event", "premature", {"type":"activate", "proposal_id":"p1"})
        self.assertEqual(refused["status"], "REJECTED")
        self.assertEqual(processor.read("consent-event")["accepted_plan"].version, 1)
        for requirement in proposal.requirements:
            processor.execute("consent-event", "approve-" + requirement.participant, {
                "type":"approve", "proposal_id":"p1", "participant":requirement.participant,
                "content_hash":requirement.content_hash, "identity_mode":"SIMULATED_PARTICIPANT"})
        activated = processor.execute("consent-event", "activate", {"type":"activate", "proposal_id":"p1"})
        self.assertEqual(activated["status"], "ACTIVATED")
        self.assertEqual(processor.read("consent-event")["accepted_plan"].version, 2)

    def test_infeasible_search_does_not_look_up_missing_proposal_or_start_workflow(self):
        repository = InMemoryRepository()
        starts = []
        class WorkflowClient:
            def start_execution(self, **kwargs):
                starts.append(kwargs)
        event = core.Event("protected", (core.Activity("service", 2, 0, (0, 2),
            state=core.State.ACCEPTED, consent_to_move=False, change_prohibited=True),))
        with patch.dict(os.environ, {"PURSUIT_TABLE":"local", "PURSUIT_EXPIRY_STATE_MACHINE_ARN":"arn:local"}), \
             patch.object(lambda_handler, "DynamoDBRepository", side_effect=lambda client, table: repository), \
             patch.object(lambda_handler.boto3, "client", side_effect=lambda service: WorkflowClient() if service == "stepfunctions" else object()):
            lambda_handler.handler({"event_id":"infeasible", "command_id":"create",
                "command":{"type":"create_event", "event":encode(event), "participants":{"service":"lead"}}}, None)
            disruption = recovery.ObservedDisruption("outside", "observed:service", 2,
                ("service",), actual_start=3, commitment_id="service")
            lambda_handler.handler({"event_id":"infeasible", "command_id":"disruption",
                "command":encode({"type":"record_disruption", "disruption":disruption})}, None)
            result = lambda_handler.handler({"event_id":"infeasible", "command_id":"search",
                "command":{"type":"generate_proposal", "proposal_id":"no-plan", "search_bound":100}}, None)
        self.assertEqual(result["status"], "INFEASIBLE")
        self.assertEqual(starts, [])


if __name__ == "__main__":
    unittest.main()
