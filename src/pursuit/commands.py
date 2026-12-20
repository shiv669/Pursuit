"""Idempotent command boundary shared by local and Lambda entry points."""

from hashlib import sha256
from dataclasses import replace
import json
import time

from . import core as core
from . import recovery as recovery
from .repository import Repository, canonical, decode, store_restore, store_snapshot


class CommandError(Exception):
    pass


class EventNotFound(CommandError):
    pass


MAX_SEARCH_BOUND = 40000
MAX_WHATSAPP_DRAFTS_PER_EVENT = 40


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
            "memberships": dict(aggregate.get("memberships", {})),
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
            "whatsapp_drafts": tuple(aggregate.get("whatsapp_drafts", {}).values()),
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

        registration = None
        if command.get("type") == "assign_member" and command.get("whatsapp_number"):
            try:
                registration = self.repository.prepare_whatsapp_registration(
                    command["whatsapp_number"], event_id, command["subject"], command["participant"])
            except ValueError as exc:
                raise CommandError(str(exc)) from exc

        for _ in range(self.conflict_retries):
            row = self.repository.read(event_id)
            expected_revision = None if row is None else row[0]
            prior = self.repository.receipt(event_id, command_id)
            if prior:
                if prior["request_hash"] != request_hash:
                    raise CommandError("command_id was already used with different content")
                return prior["outcome"]
            try:
                if (command.get("expected_revision") is not None
                        and command.get("expected_revision") != expected_revision):
                    raise CommandError("event changed after this report was interpreted; review the current event and try again")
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
                args = (event_id, expected_revision, state if changed else None,
                        command_id, request_hash, outcome)
                committed = (self.repository.commit(*args, whatsapp_registration=registration)
                             if registration else self.repository.commit(*args))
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
        actor_subject = command.get("_authenticated_subject")
        if kind == "create_event":
            if aggregate is not None:
                raise CommandError("event already exists")
            if actor_subject is not None:
                creator = command.get("memberships", {}).get(actor_subject, {})
                if creator.get("role") != "COORDINATOR":
                    raise CommandError("authenticated event creator must be its coordinator")
            event = command["event"]
            if not isinstance(event, core.Event):
                event = decode(event)
            participants = command["participants"]
            plan = recovery.plan_from_core(event, core.initial_plan(event), participants)
            scope = command.get("approval_scope", "participant")
            store = recovery.RecoveryStore(plan, set(participants.values()), event=event,
                                           approval_scope=scope)
            aggregate = {"store": store_snapshot(store), "history": [],
                         "memberships": dict(command.get("memberships", {})),
                         "whatsapp_drafts": {}}
            return aggregate, {"status": "CREATED", "plan_version": plan.version}

        if aggregate is None:
            raise CommandError("event not found")
        aggregate = decode(aggregate)
        store = store_restore(aggregate["store"])
        if actor_subject is not None and kind != "redeem_invitation":
            membership = aggregate.get("memberships", {}).get(actor_subject)
            if membership is None:
                raise CommandError("authenticated identity is not an event member")
            coordinator_only = {"assign_member", "record_disruption", "generate_proposal", "activate",
                                "confirm_whatsapp_draft", "reject_whatsapp_draft", "issue_invitation"}
            participant_only = {"approve", "reject_proposal", "submit_participant_report"}
            if kind in coordinator_only and membership.get("role") != "COORDINATOR":
                raise CommandError("coordinator membership changed before command commit")
            if kind in participant_only and (membership.get("role") != "PARTICIPANT"
                    or membership.get("participant") != command.get("participant")):
                raise CommandError("participant membership changed before command commit")
        if kind == "assign_member":
            subject = str(command["subject"])
            role = command["role"]
            if role not in ("COORDINATOR", "PARTICIPANT"):
                raise CommandError("role must be COORDINATOR or PARTICIPANT")
            participant = command.get("participant")
            if role == "PARTICIPANT" and participant not in store.authorized:
                raise CommandError("participant is not assigned to this event")
            memberships = aggregate.setdefault("memberships", {})
            previous = memberships.get(subject, {})
            membership = {"role": role, "participant": participant}
            if (role == "PARTICIPANT" and previous.get("role") == role
                    and previous.get("participant") == participant and "whatsapp_number" not in command):
                if previous.get("whatsapp_number"):
                    membership["whatsapp_number"] = previous["whatsapp_number"]
            memberships[subject] = membership
            if command.get("whatsapp_number"):
                if role != "PARTICIPANT":
                    raise CommandError("WhatsApp registration is only available for participants")
                memberships[subject]["whatsapp_number"] = command["whatsapp_number"]
            return aggregate, {"status": "MEMBER_ASSIGNED", "subject": subject, "role": role}
        if kind == "issue_invitation":
            if aggregate.get("memberships", {}).get(actor_subject, {}).get("role") != "COORDINATOR":
                raise CommandError("coordinator membership required")
            participant = command.get("participant")
            if participant not in store.authorized:
                raise CommandError("invitation must target an assigned participant")
            digest = command.get("token_digest")
            expiry = command.get("expires_at_epoch")
            if not isinstance(digest, str) or len(digest) != 64:
                raise CommandError("invitation token digest is invalid")
            if isinstance(expiry, bool) or not isinstance(expiry, int) or not int(time.time()) < expiry <= int(time.time()) + 604800:
                raise CommandError("invitation expiry must be within seven days")
            invitations = aggregate.setdefault("invitations", {})
            for stale, value in tuple(invitations.items()):
                if value.get("expires_at_epoch", 0) <= int(time.time()) or value.get("revoked") or value.get("redeemed_by"):
                    invitations.pop(stale, None)
            if len(invitations) >= 100:
                raise CommandError("too many active invitations; wait for one to expire")
            for prior in invitations.values():
                if prior.get("participant") == participant and not prior.get("redeemed_by"):
                    prior["revoked"] = True
            if digest in invitations:
                raise CommandError("invitation already exists")
            invitations[digest] = {"participant": participant, "expires_at_epoch": expiry,
                                   "redeemed_by": None}
            return aggregate, {"status": "INVITATION_CREATED", "participant": participant,
                               "expires_at_epoch": expiry}
        if kind == "redeem_invitation":
            if not actor_subject:
                raise CommandError("authenticated identity is required to join")
            digest = command.get("token_digest")
            invite = aggregate.setdefault("invitations", {}).get(digest)
            if (not invite or invite.get("revoked") or invite.get("redeemed_by")
                    or invite.get("expires_at_epoch", 0) <= int(time.time())):
                raise CommandError("invitation is invalid, expired, or already used")
            if actor_subject in aggregate.get("memberships", {}):
                raise CommandError("identity already has event membership")
            invite["redeemed_by"] = actor_subject
            aggregate.setdefault("memberships", {})[actor_subject] = {
                "role": "PARTICIPANT", "participant": invite["participant"]}
            return aggregate, {"status": "INVITATION_ACCEPTED", "participant": invite["participant"]}
        if kind == "receive_whatsapp_draft":
            if command.get("twilio_signature_valid") is not True:
                raise CommandError("verified Twilio signature required")
            subject = command["subject"]
            member = aggregate.get("memberships", {}).get(subject)
            if (not member or member.get("role") != "PARTICIPANT"
                    or member.get("participant") != command.get("participant")
                    or member.get("whatsapp_number") != command.get("whatsapp_number")):
                raise CommandError("WhatsApp sender registration does not match event membership")
            drafts = aggregate.setdefault("whatsapp_drafts", {})
            if len(drafts) >= MAX_WHATSAPP_DRAFTS_PER_EVENT:
                resolved = sorted((item for item in drafts.values() if item.get("status") != "PENDING"),
                                  key=lambda item: item.get("created_at", 0))
                for old in resolved[:len(drafts) - MAX_WHATSAPP_DRAFTS_PER_EVENT + 1]:
                    drafts.pop(old["draft_id"], None)
                if len(drafts) >= MAX_WHATSAPP_DRAFTS_PER_EVENT:
                    raise CommandError("WhatsApp draft queue is full; resolve pending reports first")
            draft_id = command["message_sid"]
            if draft_id in drafts:
                raise CommandError("WhatsApp message already has a draft")
            drafts[draft_id] = {"draft_id": draft_id, "message": command["message"],
                "subject": subject, "participant": member["participant"], "status": "PENDING",
                "disruption": command["disruption"], "created_at": int(time.time())}
            aggregate["store"] = store_snapshot(store)
            return aggregate, {"status": "WHATSAPP_DRAFT_CREATED", "draft_id": draft_id}
        if kind == "submit_participant_report":
            subject = actor_subject
            member = aggregate.get("memberships", {}).get(subject)
            if (not member or member.get("role") != "PARTICIPANT"
                    or member.get("participant") != command.get("participant")):
                raise CommandError("participant report identity does not match event membership")
            target, target_kind = command.get("target"), command.get("target_kind")
            plan_items = store.active.by_id()
            event_model = store._event
            if target_kind == "activity_window":
                assigned = plan_items.get(target)
                permitted = bool(assigned and assigned.participant == member["participant"])
            elif target_kind == "resource_window" and event_model is not None:
                configured = {name for name, _, _ in event_model.resource_windows}
                affected = {activity.name for activity in event_model.activities
                            if target in activity.resources + activity.alternatives}
                permitted = target in configured and any(
                    plan_items.get(name) and plan_items[name].participant == member["participant"]
                    for name in affected)
            else:
                permitted = False
            if not permitted:
                raise CommandError("reported activity or resource is not assigned to this participant")
            message = command.get("message")
            if not isinstance(message, str) or not message.strip() or len(message) > 1200:
                raise CommandError("report must contain 1 to 1200 characters")
            drafts = aggregate.setdefault("whatsapp_drafts", {})
            draft_id = command["draft_id"]
            if draft_id in drafts:
                raise CommandError("participant report draft already exists")
            if len(drafts) >= MAX_WHATSAPP_DRAFTS_PER_EVENT:
                raise CommandError("report queue is full; resolve pending reports first")
            drafts[draft_id] = {"draft_id": draft_id, "message": message,
                "subject": subject, "participant": member["participant"],
                "source": "WEB", "status": "PENDING",
                "disruption": command["disruption"], "created_at": int(time.time())}
            aggregate["store"] = store_snapshot(store)
            return aggregate, {"status": "PARTICIPANT_REPORT_CREATED", "draft_id": draft_id}
        if kind == "confirm_whatsapp_draft":
            draft_id = command["draft_id"]
            draft = aggregate.get("whatsapp_drafts", {}).get(draft_id)
            if not draft or draft.get("status") != "PENDING":
                raise CommandError("WhatsApp disruption draft is no longer pending")
            disruption = draft["disruption"]
            if not isinstance(disruption, recovery.ObservedDisruption):
                disruption = decode(disruption)
            store.observe(disruption)
            draft["status"] = "CONFIRMED"
            aggregate["store"] = store_snapshot(store)
            return aggregate, {"status": "RECORDED", "draft_id": draft_id,
                               "blocked": sorted(store.blocked)}
        if kind == "reject_whatsapp_draft":
            draft = aggregate.get("whatsapp_drafts", {}).get(command["draft_id"])
            if not draft or draft.get("status") != "PENDING":
                raise CommandError("WhatsApp disruption draft is no longer pending")
            draft["status"] = "REJECTED"
            return aggregate, {"status": "DRAFT_REJECTED", "draft_id": command["draft_id"]}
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
            requested_bound = command.get("search_bound", 20000)
            if isinstance(requested_bound, bool) or not isinstance(requested_bound, int):
                raise CommandError("search_bound must be an integer from 1 to 40000")
            if not 1 <= requested_bound <= MAX_SEARCH_BOUND:
                raise CommandError("search_bound must be an integer from 1 to 40000")
            search = store.search(requested_bound)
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
            if command.get("identity_mode") not in ("SIMULATED_PARTICIPANT", "COGNITO_AUTHENTICATED"):
                raise CommandError("approval requires an identified participant")
            approval = store.approve(command["proposal_id"], command["participant"], command["content_hash"])
            outcome = {"status": "APPROVED", "participant": approval.participant,
                       "proposal_id": command["proposal_id"]}
        elif kind == "reject_proposal":
            if command.get("identity_mode") not in ("SIMULATED_PARTICIPANT", "COGNITO_AUTHENTICATED"):
                raise CommandError("rejection requires an identified participant")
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
