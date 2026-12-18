import unittest
from dataclasses import replace

from src.pursuit import core, recovery
from src.pursuit.commands import CommandProcessor
from src.pursuit.repository import InMemoryRepository
from src.pursuit.scenarios import wedding


class TwoParticipantRecovery(unittest.TestCase):
    def test_second_disruption_retains_one_approval_and_invalidates_one(self):
        event, labels = wedding()
        event = core.Event(event.name, tuple(
            replace(activity, start=990, window=(990, 1100)) if activity.name == "ceremony" else activity
            for activity in event.activities), event.resource_windows)
        processor = CommandProcessor(InMemoryRepository())
        self.assertEqual(processor.execute("demo", "create", {
            "type": "create_event", "event": event, "participants": labels
        })["status"], "CREATED")

        processor.execute("demo", "delay", {"type": "record_disruption", "disruption":
            recovery.ObservedDisruption("late-shuttle", "observed:arrival", 2,
                ("arrival", "photos", "ceremony"), actual_start=930, commitment_id="arrival")})
        first = processor.execute("demo", "proposal-1", {"type": "generate_proposal",
            "proposal_id": "recovery-1", "search_bound": 40000, "approval_ttl_seconds": 3600})
        state = processor.read("demo")
        proposal = next(p for p in state["proposals"] if p.proposal_id == "recovery-1")
        self.assertEqual(first["status"], "PROPOSED")
        self.assertEqual({c.commitment_id: c.after_start for c in proposal.changes},
                         {"arrival": 930, "photos": 950})
        self.assertEqual({r.participant for r in proposal.requirements}, {"shuttle", "photographer"})
        for req in proposal.requirements:
            processor.execute("demo", "approve-1-" + req.participant, {"type": "approve",
                "proposal_id": proposal.proposal_id, "participant": req.participant,
                "content_hash": req.content_hash, "identity_mode": "SIMULATED_PARTICIPANT"})

        processor.execute("demo", "photo-window", {"type": "record_disruption", "disruption":
            recovery.ObservedDisruption("early-departure", "window:photos", 2,
                ("photos", "ceremony"), window_updates=(("photos", 960, 1100),))})
        processor.execute("demo", "proposal-2", {"type": "generate_proposal",
            "proposal_id": "recovery-2", "search_bound": 40000, "approval_ttl_seconds": 3600})
        newer = next(p for p in processor.read("demo")["proposals"] if p.proposal_id == "recovery-2")
        self.assertEqual({r.participant for r in newer.requirements}, {"shuttle", "photographer"})
        self.assertEqual({c.commitment_id: c.after_start for c in newer.changes},
                         {"arrival": 930, "photos": 960})
        self.assertEqual(processor.read("demo")["valid_approvals"]["recovery-2"], ("shuttle",))
        self.assertEqual(processor.read("demo")["approvals_requiring_reconsideration"]["recovery-2"], ("photographer",))
        self.assertEqual(processor.read("demo")["accepted_plan"].version, 1)
        stale = processor.execute("demo", "stale-activate", {"type": "activate", "proposal_id": "recovery-1"})
        self.assertEqual(stale["status"], "REJECTED")
        self.assertIn("superseded", stale["reason"])
        rejected = processor.execute("demo", "early-activate", {"type": "activate", "proposal_id": "recovery-2"})
        self.assertEqual(rejected["status"], "REJECTED")
        self.assertIn("required approvals", rejected["reason"])
        self.assertEqual(processor.read("demo")["accepted_plan"].version, 1)
        renewed = next(req for req in newer.requirements if req.participant == "photographer")
        processor.execute("demo", "renew-photographer", {"type": "approve",
            "proposal_id": newer.proposal_id, "participant": "photographer",
            "content_hash": renewed.content_hash, "identity_mode": "SIMULATED_PARTICIPANT"})
        activated = processor.execute("demo", "activate-current", {"type": "activate", "proposal_id": newer.proposal_id})
        self.assertEqual(activated["status"], "ACTIVATED")
        active = processor.read("demo")["accepted_plan"]
        self.assertEqual(active.version, 2)
        self.assertEqual({c.commitment_id: c.start for c in active.commitments}["arrival"], 930)
        self.assertEqual({c.commitment_id: c.start for c in active.commitments}["photos"], 960)


if __name__ == "__main__":
    unittest.main()
