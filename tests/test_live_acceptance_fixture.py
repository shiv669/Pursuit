import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from pursuit import api, core, recovery
from pursuit.commands import CommandProcessor
from pursuit.repository import InMemoryRepository
from live_acceptance import LiveRun, hard_violations


class LiveAcceptanceFixtureTests(unittest.TestCase):
    def test_fixture_exercises_the_actual_two_party_retention_contract(self):
        run = LiveRun({}, Path("acceptance-report.json"), None)
        fixture = run.fixture()
        event = api._event({k:v for k,v in fixture.items() if k != "participants"})
        processor = CommandProcessor(InMemoryRepository())
        processor.execute(run.event_id, "create", {"type":"create_event", "event":event,
            "participants":fixture["participants"]})
        processor.execute(run.event_id, "delay", {"type":"record_disruption", "disruption":
            recovery.ObservedDisruption("late-arrival", "observed:arrival", 2,
                ("arrival", "photos", "ceremony"), actual_start=930, commitment_id="arrival")})
        generated = processor.execute(run.event_id, "p1", {"type":"generate_proposal", "proposal_id":"p1",
            "search_bound":40000, "approval_ttl_seconds":900})
        current = next(p for p in processor.read(run.event_id)["proposals"] if p.proposal_id == "p1")
        self.assertEqual(generated.get("search_status"), core.SearchStatus.FEASIBLE.value)
        self.assertEqual({c.commitment_id for c in current.changes}, {"arrival", "photos"})
        self.assertEqual({r.participant for r in current.requirements}, {"shuttle", "photographer"})
        for req in current.requirements:
            processor.execute(run.event_id, "a1-" + req.participant, {"type":"approve", "proposal_id":"p1",
                "participant":req.participant, "content_hash":req.content_hash,
                "identity_mode":"SIMULATED_PARTICIPANT"})
        processor.execute(run.event_id, "photo-window", {"type":"record_disruption", "disruption":
            recovery.ObservedDisruption("photo-window", "window:photos", 2, ("photos", "ceremony"),
                window_updates=(("photos", 960, 1100),))})
        processor.execute(run.event_id, "p2", {"type":"generate_proposal", "proposal_id":"p2",
            "search_bound":40000, "approval_ttl_seconds":900})
        state = processor.read(run.event_id)
        self.assertEqual(state["valid_approvals"]["p2"], ("shuttle",))
        self.assertEqual(state["approvals_requiring_reconsideration"]["p2"], ("photographer",))
        self.assertEqual(state["accepted_plan"].version, 1)
        original = {c.commitment_id: {"start":c.start, "resource":c.resource}
                    for c in state["accepted_plan"].commitments}
        proposal = next(p for p in state["proposals"] if p.proposal_id == "p2")
        req = next(r for r in proposal.requirements if r.participant == "photographer")
        processor.execute(run.event_id, "renew", {"type":"approve", "proposal_id":"p2",
            "participant":"photographer", "content_hash":req.content_hash,
            "identity_mode":"SIMULATED_PARTICIPANT"})
        processor.execute(run.event_id, "activate", {"type":"activate", "proposal_id":"p2"})
        self.assertEqual(hard_violations(api._plain(processor.read(run.event_id)), original), [])

    def test_impossible_protected_commitment_preserves_accepted_plan(self):
        processor = CommandProcessor(InMemoryRepository())
        event = api._event({"name":"protected refusal", "activities":[
            {"name":"service", "duration":10, "start":700, "window":[700,710],
             "state":"STARTED", "deps":[], "resources":[], "alternatives":[],
             "consent_to_move":False, "change_prohibited":True}], "resource_windows":[]})
        processor.execute("impossible", "create", {"type":"create_event", "event":event,
            "participants":{"service":"lead"}})
        before = processor.read("impossible")["accepted_plan"]
        processor.execute("impossible", "observe", {"type":"record_disruption", "disruption":
            recovery.ObservedDisruption("outside-window", "window:service", 2, ("service",),
                                        window_updates=(("service",710,720),))})
        result = processor.execute("impossible", "search", {"type":"generate_proposal",
            "proposal_id":"no-plan", "search_bound":2000})
        after = processor.read("impossible")["accepted_plan"]
        self.assertEqual(result["status"], "INFEASIBLE")
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
