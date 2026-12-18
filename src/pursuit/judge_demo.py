"""Isolated synthetic judge run backed by the production command processor."""

from __future__ import annotations

from threading import RLock
from uuid import uuid4

from . import core, recovery
from .commands import CommandProcessor
from .repository import InMemoryRepository
from .scenarios import wedding
from benchmarks.pursuit_recovery_demo import fair_approval_comparison


class JudgeDemo:
    def __init__(self):
        self._lock = RLock()
        self.reset()

    def reset(self):
        with getattr(self, "_lock", RLock()):
            self.repository = InMemoryRepository()
            self.processor = CommandProcessor(self.repository)
            self.event_id = "judge-" + uuid4().hex[:12]
            self.first_id = None
            self.second_id = None
            self.steps = []

    def _run(self, name, command):
        result = self.processor.execute(self.event_id, "judge-" + uuid4().hex, command)
        self.steps.append({"step": name, "outcome": result})
        return result

    def state(self):
        try:
            state = self.processor.read(self.event_id)
        except Exception:
            state = None
        return {"mode": "LOCAL_SYNTHETIC", "event_id": self.event_id,
                "state": state, "steps": list(self.steps)}

    def act(self, action, participant=None, value=None):
        with self._lock:
            if action == "reset":
                self.reset()
                return {"status": "RESET", "event_id": self.event_id}
            state = self.state()["state"]
            if action == "start":
                event, owners = wedding()
                event = core.Event(event.name, tuple(
                    core.Activity(a.name, a.duration, 990 if a.name == "ceremony" else a.start,
                                  (990, a.window[1]) if a.name == "ceremony" else a.window,
                                  a.state, a.deps, a.resources, a.alternatives,
                                  a.consent_to_move, a.change_prohibited)
                    for a in event.activities), event.resource_windows)
                return self._run("accepted plan", {"type": "create_event", "event": event,
                                                     "participants": owners})
            if state is None and action not in ("impossible", "compare"):
                raise ValueError("Start the synthetic event first")
            if action == "arrival":
                arrival = self._bounded(value, 935, 901, 990)
                return self._run("transport disruption", {"type": "record_disruption",
                    "disruption": recovery.ObservedDisruption("late-arrival", "observed:arrival", 2,
                        ("arrival", "photos", "ceremony"), actual_start=arrival, commitment_id="arrival")})
            if action in ("propose_first", "propose_second"):
                proposal_id = "recovery-" + uuid4().hex[:10]
                outcome = self._run("recovery proposal", {"type": "generate_proposal",
                    "proposal_id": proposal_id, "search_bound": 40000, "approval_ttl_seconds": 1800})
                if outcome.get("status") == "PROPOSED":
                    if action == "propose_first":
                        self.first_id = proposal_id
                    else:
                        self.second_id = proposal_id
                return outcome
            if action == "approve":
                if participant not in ("shuttle", "photographer"):
                    raise ValueError("Choose the simulated shuttle or photographer participant")
                proposal_id = self.first_id if not self.second_id else self.second_id
                proposal = next((p for p in state["proposals"] if p.proposal_id == proposal_id), None)
                if proposal is None:
                    raise ValueError("No current proposal is available")
                requirement = next((r for r in proposal.requirements if r.participant == participant), None)
                if requirement is None:
                    raise ValueError("This participant has no changes to approve")
                return self._run("participant approval", {"type": "approve", "proposal_id": proposal_id,
                    "participant": participant, "content_hash": requirement.content_hash,
                    "identity_mode": "SIMULATED_PARTICIPANT"})
            if action == "photography_window":
                earliest = self._bounded(value, 960, 950, 1070)
                return self._run("vendor availability changed", {"type": "record_disruption",
                    "disruption": recovery.ObservedDisruption("photo-window", "window:photos", 2,
                        ("photos", "ceremony"), window_updates=(("photos", earliest, 1100),))})
            if action == "activate_old":
                return self._run("outdated proposal activation attempt", {"type": "activate",
                    "proposal_id": self.first_id or "missing"})
            if action == "activate_current":
                return self._run("current activation attempt", {"type": "activate",
                    "proposal_id": self.second_id or "missing"})
            if action == "impossible":
                isolated = CommandProcessor(InMemoryRepository())
                event = core.Event("Protected winter service", (
                    core.Activity("service", 10, 700, (700, 710), core.State.STARTED,
                                  change_prohibited=True),))
                impossible_id = self.event_id + "-limit"
                isolated.execute(impossible_id, "create", {"type": "create_event", "event": event,
                    "participants": {"service": "venue_manager"}})
                before = isolated.read(impossible_id)["accepted_plan"]
                isolated.execute(impossible_id, "observe", {"type": "record_disruption",
                    "disruption": recovery.ObservedDisruption("closed-window", "window:service", 2,
                        ("service",), window_updates=(("service", 710, 720),))})
                result = isolated.execute(impossible_id, "search", {"type": "generate_proposal",
                    "proposal_id": "impossible", "search_bound": 2000})
                after = isolated.read(impossible_id)["accepted_plan"]
                result = {**result, "accepted_plan_preserved": before == after}
                self.steps.append({"step": "protected recovery refusal", "outcome": result})
                return result
            if action == "compare":
                result = fair_approval_comparison(20)
                outcome = {"status": "COMPUTED", "results": result}
                self.steps.append({"step": "approval policy comparison", "outcome": outcome})
                return outcome
            raise ValueError("Unknown judge demonstration action")

    @staticmethod
    def _bounded(value, default, low, high):
        if value is None:
            return default
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"time must be a whole number between {low} and {high}")
        return value
