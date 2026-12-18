"""In-memory versioned commitment proposals and dependency-scoped approvals.

Participant identities are simulated labels, not authenticated principals.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from hashlib import sha256
import json
from types import MappingProxyType
from threading import RLock
import time
from typing import Any

import pursuit_core as core


def canonical(value: Any) -> bytes:
    def encode(obj):
        if hasattr(obj, "value"):
            return obj.value
        if hasattr(obj, "__dataclass_fields__"):
            return {k: getattr(obj, k) for k in obj.__dataclass_fields__}
        raise TypeError(type(obj).__name__)
    return json.dumps(value, default=encode, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest(value: Any) -> str:
    return sha256(canonical(value)).hexdigest()


@dataclass(frozen=True)
class CommitmentVersion:
    commitment_id: str
    version: int
    start: int
    duration: int
    participant: str
    dependencies: tuple[str, ...] = ()
    state: str = "ACCEPTED"
    resource: str | None = None


@dataclass(frozen=True)
class AcceptedPlan:
    version: int
    commitments: tuple[CommitmentVersion, ...]

    def by_id(self):
        return {c.commitment_id: c for c in self.commitments}


@dataclass(frozen=True)
class ObservedDisruption:
    disruption_id: str
    assumption: str
    version: int
    affected_commitments: tuple[str, ...]
    actual_start: int | None = None
    window_updates: tuple[tuple[str, int, int], ...] = ()
    resource_windows: tuple[tuple[str, int, int], ...] | None = None
    commitment_id: str | None = None


@dataclass(frozen=True)
class ProposedChange:
    commitment_id: str
    before_version: int
    before_start: int
    after_start: int
    participant: str
    before_resource: str | None = None
    after_resource: str | None = None


class ProposalState(str, Enum):
    PROPOSED = "PROPOSED"
    SUPERSEDED = "SUPERSEDED"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True)
class ApprovalRequirement:
    participant: str
    changes: tuple[ProposedChange, ...]
    commitment_versions: tuple[tuple[str, int], ...]
    assumptions: tuple[tuple[str, int], ...]
    content_hash: str


@dataclass(frozen=True)
class Approval:
    participant: str
    content_hash: str


@dataclass(frozen=True)
class RecoveryProposal:
    proposal_id: str
    generation: int
    base_plan_version: int
    replacement: AcceptedPlan
    changes: tuple[ProposedChange, ...]
    requirements: tuple[ApprovalRequirement, ...]
    dependencies: tuple[tuple[str, tuple[str, ...]], ...]
    resolves_blocked: tuple[str, ...] = ()
    state: ProposalState = ProposalState.PROPOSED
    expires_at_epoch: int | None = None
    workflow_status: str = "NOT_CONFIGURED"


class RecoveryError(Exception):
    pass


class RecoveryStore:
    """Atomic within one process through a lock; no distributed transaction claim."""

    def __init__(self, plan: AcceptedPlan, authorized_participants: set[str], assumptions: dict[str, int] | None = None,
                 event: core.Event | None = None, approval_scope: str = "participant"):
        self._active = plan
        self._authorized = frozenset(authorized_participants)
        self._assumptions = dict(assumptions or {})
        self._event = event
        self.approval_scope = approval_scope
        if approval_scope not in ("participant", "whole", "commitment"):
            raise ValueError("approval_scope must be participant, whole, or commitment")
        self.observed_starts: dict[str, int] = dict(event.observed_starts) if event is not None else {}
        if event is not None and event.disruption:
            self.observed_starts.setdefault(event.disruption[0], event.disruption[1])
        self._disruptions: list[ObservedDisruption] = []
        self._proposals: dict[str, RecoveryProposal] = {}
        self._approvals: dict[str, dict[str, Approval]] = {}
        self._blocked: set[str] = set()
        self._lock = RLock()
        self._generation = 0
        if event is not None:
            if {a.name for a in event.activities} != set(plan.by_id()):
                raise ValueError("event activities must match accepted commitments")
            historical = replace(event, disruption=None, observed_starts=())
            starts = {c.commitment_id: c.start for c in plan.commitments}
            resources = {c.commitment_id: c.resource for c in plan.commitments if c.resource is not None}
            errors = core.validate(historical, core.Plan(tuple(sorted(starts.items())),
                                                          tuple(sorted(resources.items()))))
            if errors:
                raise ValueError("accepted plan violates authoritative constraints: " + ",".join(errors))
            self._assumptions.update(self.derive_assumptions(event, plan))

    @property
    def active(self) -> AcceptedPlan:
        return self._active

    @property
    def authorized(self):
        return self._authorized

    @property
    def assumptions(self):
        return MappingProxyType(self._assumptions)

    @property
    def disruptions(self):
        return tuple(self._disruptions)

    @property
    def proposals(self):
        return MappingProxyType(self._proposals)

    @property
    def approvals(self):
        return MappingProxyType({k: MappingProxyType(v) for k, v in self._approvals.items()})

    @property
    def blocked(self):
        return frozenset(self._blocked)

    def observe(self, disruption: ObservedDisruption) -> None:
        with self._lock:
            if disruption.version <= self._assumptions.get(disruption.assumption, 0):
                raise RecoveryError("observed assumption version must increase")
            known = set(self._active.by_id())
            if not set(disruption.affected_commitments) <= known:
                raise RecoveryError("disruption names an unknown commitment")
            target = disruption.commitment_id or disruption.assumption
            if disruption.actual_start is not None and self._event is not None and target not in known:
                raise RecoveryError("observed start names an unknown commitment")
            if self._event is not None:
                activity_names = {a.name for a in self._event.activities}
                if any(name not in activity_names for name, _, _ in disruption.window_updates):
                    raise RecoveryError("window update names an unknown activity")
            affected = set(disruption.affected_commitments)
            if not affected and self._event is not None:
                affected.update(name for name, _, _ in disruption.window_updates)
                if disruption.resource_windows is not None:
                    old_by_resource = {}
                    new_by_resource = {}
                    for resource, lo, hi in self._event.resource_windows:
                        old_by_resource.setdefault(resource, set()).add((lo, hi))
                    for resource, lo, hi in disruption.resource_windows:
                        new_by_resource.setdefault(resource, set()).add((lo, hi))
                    changed = {r for r in set(old_by_resource) | set(new_by_resource)
                               if old_by_resource.get(r, set()) != new_by_resource.get(r, set())}
                    affected.update(a.name for a in self._event.activities
                                    if changed & set(a.resources + a.alternatives))
                if disruption.actual_start is not None:
                    affected.add(target)
            if not affected:
                affected = known
            normalized = replace(disruption, affected_commitments=tuple(sorted(affected)))
            self._disruptions.append(normalized)
            self._assumptions[disruption.assumption] = disruption.version
            self._blocked.update(affected)
            if disruption.actual_start is not None:
                self.observed_starts[target] = disruption.actual_start
            if self._event is not None and disruption.window_updates:
                updates = {name: (lo, hi) for name, lo, hi in disruption.window_updates}
                previous_windows = {a.name: a.window for a in self._event.activities}
                self._event = replace(self._event, activities=tuple(
                    replace(a, window=updates[a.name]) if a.name in updates else a for a in self._event.activities))
                for name, window in updates.items():
                    key = f"window:{name}"
                    if key != disruption.assumption and previous_windows.get(name) != window:
                        self._assumptions[key] = self._assumptions.get(key, 0) + 1
            if self._event is not None and disruption.resource_windows is not None:
                old_by_resource: dict[str, set[tuple[int, int]]] = {}
                new_by_resource: dict[str, set[tuple[int, int]]] = {}
                for resource, lo, hi in self._event.resource_windows:
                    old_by_resource.setdefault(resource, set()).add((lo, hi))
                for resource, lo, hi in disruption.resource_windows:
                    new_by_resource.setdefault(resource, set()).add((lo, hi))
                changed_resources = {resource for resource in set(old_by_resource) | set(new_by_resource)
                                     if old_by_resource.get(resource, set()) != new_by_resource.get(resource, set())}
                self._event = replace(self._event, resource_windows=disruption.resource_windows)
                for resource in changed_resources:
                    key = f"resource:{resource}"
                    if key != disruption.assumption:
                        self._assumptions[key] = self._assumptions.get(key, 0) + 1
            # An observed actual start is recorded for recovery evaluation; the active
            # historical plan remains immutable but commitments can be marked unsafe.
            for pid, proposal in tuple(self._proposals.items()):
                if proposal.state == ProposalState.PROPOSED:
                    self._proposals[pid] = replace(proposal, state=ProposalState.SUPERSEDED)

    def can_execute(self, commitment_id: str) -> bool:
        """Return false for a disrupted commitment until a replacement activates."""
        with self._lock:
            return commitment_id in self._active.by_id() and commitment_id not in self._blocked

    @property
    def event(self) -> core.Event | None:
        return self._event

    def executable_commitments(self) -> tuple[CommitmentVersion, ...]:
        """Safe subset for dispatch; blocked historical commitments are excluded."""
        with self._lock:
            return tuple(c for c in self._active.commitments if c.commitment_id not in self._blocked)

    def search(self, bound: int = 20000) -> core.LocalSearchResult:
        """Run localized recovery against the current accepted versions and observations."""
        with self._lock:
            if self._event is None:
                raise RecoveryError("authoritative event constraints are required")
            active = self._active.by_id()
            activities = []
            for activity in self._event.activities:
                commitment = active[activity.name]
                ordered_resources = activity.resources
                if commitment.resource is not None:
                    ordered_resources = (commitment.resource,) + tuple(
                        r for r in activity.resources + activity.alternatives if r != commitment.resource)
                activities.append(replace(activity, start=commitment.start, resources=ordered_resources))
            search_event = replace(self._event, activities=tuple(activities),
                observed_starts=tuple(sorted(self.observed_starts.items())),
                affected_activities=tuple(sorted(self._blocked)))
            return core.localized_recovery(search_event, bound)

    @staticmethod
    def _change_payload(changes, versions, assumptions):
        return {"changes": changes, "commitment_versions": versions, "assumptions": assumptions}

    @staticmethod
    def derive_assumptions(event: core.Event, plan: AcceptedPlan) -> dict[str, int]:
        """Seed versions for all represented windows, resources, and protected states."""
        values = {f"window:{a.name}": 1 for a in event.activities}
        values.update({f"protected:{a.name}": 1 for a in event.activities
                       if a.state in (core.State.STARTED, core.State.IRREVERSIBLE, core.State.COMPLETED) or a.change_prohibited})
        resources = {name for name, _, _ in event.resource_windows}
        resources.update(r for a in event.activities for r in a.resources + a.alternatives)
        values.update({f"resource:{name}": 1 for name in resources})
        values.update({f"participant:{c.participant}": 1 for c in plan.commitments})
        if event.disruption:
            values[f"observed:{event.disruption[0]}"] = 1
        for name, _ in event.observed_starts:
            values[f"observed:{name}"] = 1
        return values

    def _derived_dependencies(self) -> dict[str, set[str]]:
        if self._event is None:
            return {c.commitment_id: set(c.dependencies) for c in self._active.commitments}
        records = self._active.by_id()
        activities = {a.name: a for a in self._event.activities}
        deps = {name: set(a.deps) for name, a in activities.items()}
        by_resource: dict[str, set[str]] = {}
        by_participant: dict[str, set[str]] = {}
        for c in self._active.commitments:
            activity = activities[c.commitment_id]
            for resource in set(activity.resources + activity.alternatives):
                by_resource.setdefault(resource, set()).add(c.commitment_id)
            by_participant.setdefault(c.participant, set()).add(c.commitment_id)
            a = activities[c.commitment_id]
            deps[c.commitment_id].add(f"window:{a.name}")
            deps[c.commitment_id].add(f"participant:{c.participant}")
            if a.state in (core.State.STARTED, core.State.IRREVERSIBLE, core.State.COMPLETED) or a.change_prohibited:
                deps[c.commitment_id].add(f"protected:{a.name}")
        for c in self._active.commitments:
            activity = activities[c.commitment_id]
            for resource in set(activity.resources + activity.alternatives):
                deps[c.commitment_id].add(f"resource:{resource}")
                deps[c.commitment_id].update(by_resource[resource] - {c.commitment_id})
            deps[c.commitment_id].update(by_participant[c.participant] - {c.commitment_id})
        for name in self.observed_starts:
            if name in deps:
                deps[name].add(f"observed:{name}")
        for disruption in self._disruptions:
            affected = set(disruption.affected_commitments)
            if not affected:
                affected = set(deps)
            for name in affected & set(deps):
                deps[name].add(disruption.assumption)
        return deps

    def create_proposal(self, proposal_id: str, starts: dict[str, int],
                        dependencies: dict[str, set[str]] | None = None,
                        resources: dict[str, str] | None = None,
                        expires_at_epoch: int | None = None) -> RecoveryProposal:
        with self._lock:
            if proposal_id in self._proposals:
                raise RecoveryError("proposal id already exists")
            old = self._active.by_id()
            if set(starts) != set(old):
                raise RecoveryError("replacement must include every commitment")
            deps = self._derived_dependencies()
            for cid, extra in (dependencies or {}).items():
                deps.setdefault(cid, set()).update(extra)
            new_resources = {c.commitment_id: c.resource for c in self._active.commitments}
            new_resources.update(resources or {})
            if set(new_resources) != set(old):
                raise RecoveryError("replacement resource map is incomplete")
            changes = tuple(sorted((ProposedChange(cid, c.version, c.start, starts[cid], c.participant,
                                                    c.resource, new_resources[cid])
                                    for cid, c in old.items() if starts[cid] != c.start or new_resources[cid] != c.resource), key=lambda x: x.commitment_id))
            unauthorized = sorted({change.participant for change in changes} - self._authorized)
            if unauthorized:
                raise RecoveryError("participants not authorized: " + ",".join(unauthorized))
            protected = {c.commitment_id for c in self._active.commitments
                         if c.state in ("STARTED", "IRREVERSIBLE", "COMPLETED")}
            if any(change.commitment_id in protected for change in changes):
                raise RecoveryError("started or protected commitment cannot move")
            replacement_items = tuple(replace(c, version=c.version + (starts[c.commitment_id] != c.start or new_resources[c.commitment_id] != c.resource),
                                              start=starts[c.commitment_id], resource=new_resources[c.commitment_id])
                                      for c in self._active.commitments)
            replacement = AcceptedPlan(self._active.version + 1, replacement_items)
            self._validate_replacement(replacement)
            affected = {x.commitment_id for x in changes}
            # Include direct/transitive assumption dependencies only when explicitly declared.
            requirements = []
            for person in sorted({x.participant for x in changes}):
                person_changes = tuple(x for x in changes if x.participant == person)
                commitment_ids_set = set()
                assumption_ids = set()
                pending = [x.commitment_id for x in person_changes]
                visited = set()
                while pending:
                    token = pending.pop()
                    if token in visited:
                        continue
                    visited.add(token)
                    if token in self._assumptions:
                        assumption_ids.add(token)
                    if token in old:
                        commitment_ids_set.add(token)
                        pending.extend(deps.get(token, set()))
                commitment_ids = sorted(commitment_ids_set)
                versions = tuple((cid, old[cid].version) for cid in commitment_ids)
                assumptions = tuple((ass, self._assumptions[ass]) for ass in sorted(assumption_ids))
                if self.approval_scope == "commitment":
                    versions = tuple((x.commitment_id, old[x.commitment_id].version) for x in person_changes)
                    assumptions = ()
                payload = self._change_payload(person_changes, versions, assumptions)
                if self.approval_scope == "whole":
                    payload = self._change_payload(changes,
                        tuple((c.commitment_id, c.version) for c in self._active.commitments),
                        tuple(sorted(self._assumptions.items())))
                    payload = {"participant": person, **payload}
                requirements.append(ApprovalRequirement(person, person_changes, versions, assumptions, digest(payload)))
            self._generation += 1
            # Clear a block only when the observation has a hard-constraint
            # representation; free-form disruption labels stay blocked.
            modeled = {cid for cid in self._blocked
                       if any(cid in d.affected_commitments for d in self._disruptions)
                       and all((cid not in d.affected_commitments) or
                               d.actual_start is not None or bool(d.window_updates) or
                               d.resource_windows is not None for d in self._disruptions)}
            resolved = modeled & self._blocked
            proposal = RecoveryProposal(proposal_id, self._generation, self._active.version, replacement, changes,
                                        tuple(requirements), tuple(sorted((k, tuple(sorted(v))) for k, v in deps.items())),
                                        tuple(sorted(resolved)), expires_at_epoch=expires_at_epoch)
            self._proposals[proposal_id] = proposal
            self._approvals[proposal_id] = {}
            # Carry approval only when participant's exact hash remains identical and
            # the previous proposal has a corresponding, still-current requirement.
            prior = [p for p in self._proposals.values() if p.proposal_id != proposal_id and p.state == ProposalState.SUPERSEDED]
            for oldp in prior:
                for req in proposal.requirements:
                    oldreq = next((r for r in oldp.requirements if r.participant == req.participant), None)
                    oldapproval = self._approvals.get(oldp.proposal_id, {}).get(req.participant)
                    if oldreq and oldapproval and oldreq.content_hash == req.content_hash == oldapproval.content_hash:
                        self._approvals[proposal_id][req.participant] = oldapproval
            return proposal

    def approve(self, proposal_id: str, participant: str, content_hash: str) -> Approval:
        with self._lock:
            proposal = self._get_proposal(proposal_id)
            if proposal.state != ProposalState.PROPOSED:
                raise RecoveryError("proposal is not current")
            if proposal.expires_at_epoch is not None and int(time.time()) >= proposal.expires_at_epoch:
                raise RecoveryError("proposal approval deadline has passed")
            if participant not in self._authorized:
                raise RecoveryError("unauthorized participant")
            req = next((r for r in proposal.requirements if r.participant == participant), None)
            if req is None:
                raise RecoveryError("participant has no assigned changes")
            if content_hash != req.content_hash:
                raise RecoveryError("stale or mismatched approval content")
            if participant in self._approvals[proposal_id]:
                raise RecoveryError("duplicate approval")
            approval = Approval(participant, content_hash)
            self._approvals[proposal_id][participant] = approval
            return approval

    def missing_approvals(self, proposal_id: str) -> tuple[str, ...]:
        p = self._get_proposal(proposal_id)
        return tuple(r.participant for r in p.requirements if self._approvals[proposal_id].get(r.participant, Approval("", "")).content_hash != r.content_hash)

    def reject(self, proposal_id: str, participant: str) -> None:
        with self._lock:
            proposal = self._get_proposal(proposal_id)
            if proposal.state != ProposalState.PROPOSED:
                raise RecoveryError("proposal is not current")
            if participant not in self._authorized or participant not in {r.participant for r in proposal.requirements}:
                raise RecoveryError("participant is not authorized for this proposal")
            self._proposals[proposal_id] = replace(proposal, state=ProposalState.REJECTED)

    def _validate_replacement(self, plan: AcceptedPlan) -> None:
        if self._event is None:
            raise RecoveryError("authoritative event constraints are required")
        errors = self._hard_errors(plan)
        if errors:
            raise RecoveryError("hard constraints fail: " + ",".join(errors))

    def _hard_errors(self, plan: AcceptedPlan) -> list[str]:
        if self._event is None:
            return ["authoritative event constraints unavailable"]
        active = self._active.by_id()
        activities = tuple(replace(a, start=active[a.name].start) for a in self._event.activities)
        ev = replace(self._event, activities=activities, observed_starts=tuple(sorted(self.observed_starts.items())))
        starts = {c.commitment_id: c.start for c in plan.commitments}
        assignments = {c.commitment_id: c.resource for c in plan.commitments if c.resource is not None}
        ev = replace(ev, affected_activities=tuple(sorted(self._blocked)))
        return core.validate(ev, core.Plan(tuple(sorted(starts.items())), tuple(sorted(assignments.items()))))

    def activate(self, proposal_id: str) -> AcceptedPlan:
        with self._lock:
            p = self._get_proposal(proposal_id)
            if p.state != ProposalState.PROPOSED:
                raise RecoveryError("superseded or inactive proposal")
            if p.expires_at_epoch is not None and int(time.time()) >= p.expires_at_epoch:
                raise RecoveryError("proposal approval deadline has passed")
            if self._active.version != p.base_plan_version:
                raise RecoveryError("accepted plan version changed")
            if self.missing_approvals(proposal_id):
                raise RecoveryError("required approvals missing or invalid")
            for req in p.requirements:
                if tuple((cid, self._active.by_id()[cid].version) for cid, _ in req.commitment_versions) != req.commitment_versions:
                    raise RecoveryError("commitment dependency changed")
                if tuple((a, self._assumptions.get(a, -1)) for a, _ in req.assumptions) != req.assumptions:
                    raise RecoveryError("assumption dependency changed")
            self._validate_replacement(p.replacement)
            if self._blocked - set(p.resolves_blocked):
                raise RecoveryError("blocked commitments remain unresolved")
            self._active = p.replacement
            self._blocked.difference_update(p.resolves_blocked)
            self._proposals[proposal_id] = replace(p, state=ProposalState.ACTIVE)
            for other_id, other in tuple(self._proposals.items()):
                if other_id != proposal_id and other.state == ProposalState.PROPOSED:
                    self._proposals[other_id] = replace(other, state=ProposalState.SUPERSEDED)
            return self._active

    def expire_proposal(self, proposal_id: str, expected_generation: int) -> bool:
        """Expire only the matching current generation after its persisted deadline."""
        with self._lock:
            proposal = self._get_proposal(proposal_id)
            if proposal.state != ProposalState.PROPOSED or proposal.generation != expected_generation:
                return False
            now = int(time.time())
            if proposal.expires_at_epoch is None or now < proposal.expires_at_epoch:
                return False
            self._proposals[proposal_id] = replace(proposal, state=ProposalState.EXPIRED,
                                                   workflow_status="EXPIRED")
            return True

    def set_workflow_status(self, proposal_id: str, status: str) -> None:
        if status not in ("RUNNING", "START_FAILED", "NOT_CONFIGURED", "EXPIRED", "ALREADY_EXISTS"):
            raise RecoveryError("invalid workflow status")
        with self._lock:
            proposal = self._get_proposal(proposal_id)
            self._proposals[proposal_id] = replace(proposal, workflow_status=status)

    def _get_proposal(self, proposal_id):
        try:
            return self._proposals[proposal_id]
        except KeyError as e:
            raise RecoveryError("unknown proposal") from e


def plan_from_core(event: core.Event, plan: core.Plan, participants: dict[str, str], version: int = 1) -> AcceptedPlan:
    starts = plan.start_map()
    resources = plan.resource_map()
    records = tuple(CommitmentVersion(a.name, version, starts[a.name], a.duration,
                                      participants[a.name], tuple(a.deps), a.state.value,
                                      resources.get(a.name)) for a in event.activities)
    return AcceptedPlan(version, records)


def requirements_for(proposal: RecoveryProposal) -> dict[str, ApprovalRequirement]:
    return {r.participant: r for r in proposal.requirements}
