"""Idempotent command boundary shared by local and Lambda entry points."""

from hashlib import sha256
from dataclasses import replace
import json
import time

import pursuit_core as core
import pursuit_recovery as recovery
from pursuit_repository import Repository, canonical, decode, store_restore, store_snapshot


class CommandError(Exception):
    pass


class EventNotFound(CommandError):
    pass


class CommandProcessor:
    def __init__(self, repository: Repository, conflict_retries: int = 3):
        self.repository = repository
        self.conflict_retries = max(1, conflict_retries)

    def read(self, event_id: str):
        row = self.repository.read(event_id)
        if row is None:
            raise EventNotFound("event not found")
        revision, data = row
        aggregate = decode(data)
        store = store_restore(aggregate["store"])
        now = int(time.time())
        visible_proposals = tuple(
            replace(p, state=recovery.ProposalState.EXPIRED)
            if p.state == recovery.ProposalState.PROPOSED and p.expires_at_epoch is not None
            and now >= p.expires_at_epoch else p
            for p in store.proposals.values())
        valid_approvals, reconsider = {}, {}
        approvals = {}
        for proposal in visible_proposals:
            proposal_id = proposal.proposal_id
            accepted = store.approvals.get(proposal_id, {})
            approvals[proposal_id] = tuple(sorted(accepted))
            valid = tuple(sorted(req.participant for req in proposal.requirements
                if proposal.state == recovery.ProposalState.PROPOSED
                and accepted.get(req.participant, recovery.Approval("", "")).content_hash == req.content_hash))
            valid_approvals[proposal_id] = valid
            reconsider[proposal_id] = (tuple(sorted(req.participant for req in proposal.requirements
                if req.participant not in valid)) if proposal.state == recovery.ProposalState.PROPOSED else ())
        return {
            "event_id": event_id, "revision": revision,
            "event": store.event,
            "participants": {c.commitment_id: c.participant for c in store.active.commitments},
            "assumptions": dict(store.assumptions),
            "accepted_plan": store.active,
            "blocked_commitments": tuple(sorted(store.blocked)),
            "incoming_disruptions": store.disruptions,
            "proposals": visible_proposals,
            "valid_approvals": valid_approvals,
            "approvals": approvals,
            "approvals_requiring_reconsideration": reconsider,
            "alternative_recovery_candidates": tuple(p for p in visible_proposals
                if p.state == recovery.ProposalState.PROPOSED),
            "history": tuple(aggregate.get("history", ())),
        }

    def execute(self, event_id: str, command_id: str, command: dict):
        if not command_id:
            raise CommandError("modifying commands require command_id")
        request_hash = sha256(canonical(command).encode("utf-8")).hexdigest()
        prior = self.repository.receipt(event_id, command_id)
        if prior:
            if prior["request_hash"] != request_hash:
                raise CommandError("command_id was already used with different content")
            return prior["outcome"]

        # Normalize a deadline once per accepted command. The caller's original
        # command hash remains the idempotency key across lost-response retries.
        if command.get("type") == "generate_proposal" and "expires_at_epoch" not in command:
            ttl = int(command.get("approval_ttl_seconds", 3600))
            if ttl < 60 or ttl > 30 * 24 * 3600:
                raise CommandError("approval_ttl_seconds must be between 60 and 2592000")
            command = {**command, "expires_at_epoch": int(time.time()) + ttl}

        for _ in range(self.conflict_retries):
            row = self.repository.read(event_id)
            expected_revision = None if row is None else row[0]
            prior = self.repository.receipt(event_id, command_id)
            if prior:
                if prior["request_hash"] != request_hash:
                    raise CommandError("command_id was already used with different content")
                return prior["outcome"]
            try:
                state, outcome = self._apply(event_id, command, None if row is None else decode(row[1]))
                changed = state is not None
                if changed:
                    history = list(state.get("history", []))
                    history.append({"command_id": command_id, "type": command.get("type"),
                                    "at": int(time.time()), "outcome": outcome["status"]})
                    state["history"] = history
            except (recovery.RecoveryError, CommandError, ValueError, KeyError) as exc:
                state, outcome, changed = None, {"status": "REJECTED", "reason": str(exc)}, False
            outcome = {**outcome, "event_id": event_id,
                       "revision": (expected_revision or 0) + (1 if changed else 0)}
            try:
                committed = self.repository.commit(event_id, expected_revision, state if changed else None,
                                                   command_id, request_hash, outcome)
            except ValueError as exc:
                outcome = {"status": "REJECTED", "reason": f"state transition not persisted: {exc}",
                           "event_id": event_id, "revision": expected_revision or 0}
                committed = self.repository.commit(event_id, expected_revision, None,
                                                   command_id, request_hash, outcome)
            if committed:
                return outcome
            prior = self.repository.receipt(event_id, command_id)
            if prior:
                if prior["request_hash"] != request_hash:
                    raise CommandError("command_id was already used with different content")
                return prior["outcome"]
        raise CommandError("event changed during command; retry with a new command_id")

    def _apply(self, event_id, command, aggregate):
        kind = command.get("type")
        if kind == "create_event":
            if aggregate is not None:
                raise CommandError("event already exists")
            event = command["event"]
            if not isinstance(event, core.Event):
                event = decode(event)
            participants = command["participants"]
            plan = recovery.plan_from_core(event, core.initial_plan(event), participants)
            scope = command.get("approval_scope", "participant")
            store = recovery.RecoveryStore(plan, set(participants.values()), event=event,
                                           approval_scope=scope)
            aggregate = {"store": store_snapshot(store), "history": []}
            return aggregate, {"status": "CREATED", "plan_version": plan.version}

        if aggregate is None:
            raise CommandError("event not found")
        aggregate = decode(aggregate)
        store = store_restore(aggregate["store"])
        if kind == "record_disruption":
            disruption = command["disruption"]
            if not isinstance(disruption, recovery.ObservedDisruption):
                disruption = decode(disruption)
            store.observe(disruption)
            outcome = {"status": "RECORDED", "blocked": sorted(store.blocked)}
        elif kind == "generate_proposal":
            deadline = int(command["expires_at_epoch"])
            now = int(time.time())
            if deadline <= now or deadline > now + 30 * 24 * 3600:
                raise CommandError("proposal deadline must be in the next 30 days")
            search = store.search(int(command.get("search_bound", 20000)))
            if search.result.plan is None:
                return None, {"status": search.result.status.value, "explored": search.result.explored}
            proposal = store.create_proposal(command["proposal_id"], search.result.plan.start_map(),
                                             resources=search.result.plan.resource_map(),
                                             expires_at_epoch=deadline)
            outcome = {"status": "PROPOSED", "proposal_id": proposal.proposal_id,
                       "search_status": search.result.status.value, "explored": search.result.explored,
                       "generation": proposal.generation, "expires_at_epoch": proposal.expires_at_epoch,
                       "changes": [c.commitment_id for c in proposal.changes],
                       "required_approvals": [r.participant for r in proposal.requirements]}
        elif kind == "expire_proposal":
            proposal = store.proposals.get(command["proposal_id"])
            if proposal is None:
                raise CommandError("unknown proposal")
            expired = store.expire_proposal(command["proposal_id"], int(command["expected_generation"]))
            if expired:
                aggregate["store"] = store_snapshot(store)
                return aggregate, {"status": "EXPIRED", "proposal_id": command["proposal_id"]}
            status = "SUPERSEDED" if proposal.state != recovery.ProposalState.PROPOSED or proposal.generation != int(command["expected_generation"]) else "NOT_DUE"
            return None, {"status": status, "proposal_id": command["proposal_id"]}
        elif kind == "set_workflow_status":
            store.set_workflow_status(command["proposal_id"], command["status"])
            outcome = {"status": "WORKFLOW_STATUS_RECORDED", "proposal_id": command["proposal_id"],
                       "workflow_status": command["status"]}
        elif kind == "approve":
            if command.get("identity_mode") != "SIMULATED_PARTICIPANT":
                raise CommandError("CLI prototype approvals require an explicitly simulated participant")
            approval = store.approve(command["proposal_id"], command["participant"], command["content_hash"])
            outcome = {"status": "APPROVED", "participant": approval.participant,
                       "proposal_id": command["proposal_id"]}
        elif kind == "reject_proposal":
            if command.get("identity_mode") != "SIMULATED_PARTICIPANT":
                raise CommandError("CLI prototype rejections require an explicitly simulated participant")
            store.reject(command["proposal_id"], command["participant"])
            outcome = {"status": "PROPOSAL_REJECTED", "proposal_id": command["proposal_id"]}
        elif kind == "activate":
            active = store.activate(command["proposal_id"])
            outcome = {"status": "ACTIVATED", "proposal_id": command["proposal_id"],
                       "plan_version": active.version}
        else:
            raise CommandError(f"unknown command type: {kind}")
        aggregate["store"] = store_snapshot(store)
        return aggregate, outcome
