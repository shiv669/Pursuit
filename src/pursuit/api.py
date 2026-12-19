"""Allow-listed HTTP API boundary for API Gateway Cognito JWT events."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass, replace
from enum import Enum
import json
import hashlib
import os
import re
import secrets
import time
from uuid import uuid4

from . import core as core
from . import recovery as recovery
from .commands import CommandError, EventNotFound, MAX_SEARCH_BOUND
from .repository import decode


EVENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
WHATSAPP_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")


def _plain(value):
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {key: _plain(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_plain(item) for item in value]
    return value


def _reply(status, value):
    return {"statusCode": status, "headers": {"content-type": "application/json",
            "cache-control": "no-store"}, "body": json.dumps(value, separators=(",", ":"))}


def _claims(request):
    try:
        auth = request["requestContext"]["authorizer"]["jwt"]
        claims = auth["claims"]
    except (KeyError, TypeError):
        raise PermissionError("verified Cognito access token required")
    expected_issuer = os.environ.get("PURSUIT_COGNITO_ISSUER")
    expected_client = os.environ.get("PURSUIT_COGNITO_CLIENT_ID")
    now = int(time.time())
    if not expected_issuer or not expected_client:
        raise RuntimeError("Cognito issuer and public client must be configured")
    if (claims.get("iss") != expected_issuer or claims.get("client_id") != expected_client
            or claims.get("token_use") != "access" or not claims.get("sub")):
        raise PermissionError("token issuer, client, type, or subject is invalid")
    try:
        if int(claims.get("exp", 0)) <= now or int(claims.get("nbf", 0)) > now:
            raise PermissionError("access token is expired or not yet valid")
    except (TypeError, ValueError):
        raise PermissionError("access token time claims are invalid")
    raw_scopes = auth.get("scopes", "")
    scopes = set(raw_scopes.split() if isinstance(raw_scopes, str) else raw_scopes)
    return claims, scopes


def _body(request):
    raw = request.get("body") or "{}"
    if request.get("isBase64Encoded"):
        raise ValueError("base64 request bodies are not supported")
    if len(raw.encode("utf-8")) > 16384:
        raise ValueError("request body exceeds 16 KiB")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("request body must be a JSON object")
    return data


def _search_bound(body):
    value = body.get("search_bound", 20000)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_SEARCH_BOUND:
        raise ValueError(f"search_bound must be an integer from 1 to {MAX_SEARCH_BOUND}")
    return value


def _event(data):
    activities = []
    for item in data["activities"]:
        fields = dict(item)
        fields["window"] = tuple(fields["window"])
        fields["deps"] = tuple(fields.get("deps", ()))
        fields["resources"] = tuple(fields.get("resources", ()))
        fields["alternatives"] = tuple(fields.get("alternatives", ()))
        fields["state"] = core.State(fields.get("state", "PROPOSED"))
        activities.append(core.Activity(**fields))
    return core.Event(data["name"], tuple(activities),
        tuple(tuple(row) for row in data.get("resource_windows", ())))


def _disruption(data):
    fields = dict(data)
    fields["affected_commitments"] = tuple(fields["affected_commitments"])
    if fields.get("window_updates") is not None:
        fields["window_updates"] = tuple(tuple(x) for x in fields["window_updates"])
    if fields.get("resource_windows") is not None:
        fields["resource_windows"] = tuple(tuple(x) for x in fields["resource_windows"])
    return recovery.ObservedDisruption(**fields)


def _membership(state, subject):
    membership = state.get("memberships", {}).get(subject)
    if not membership:
        raise PermissionError("this identity is not a member of the event")
    return membership


def _participant_view(state, participant):
    owners = {key for key, value in state["participants"].items() if value == participant}
    event = state["event"]
    visible_event = replace(event, activities=tuple(a for a in event.activities if a.name in owners))
    visible_plan = replace(state["accepted_plan"], commitments=tuple(
        c for c in state["accepted_plan"].commitments if c.commitment_id in owners))
    proposals = []
    for proposal in state["proposals"]:
        changes = tuple(c for c in proposal.changes if c.participant == participant)
        if not changes:
            continue
        requirements = tuple(r for r in proposal.requirements if r.participant == participant)
        relevant_ids = {cid for req in requirements for cid, _ in req.commitment_versions}
        relevant_ids.update(change.commitment_id for change in changes)
        replacement = replace(proposal.replacement, commitments=tuple(
            c for c in proposal.replacement.commitments if c.participant == participant))
        dependencies = tuple((cid, tuple(dep for dep in deps if dep in relevant_ids))
                             for cid, deps in proposal.dependencies if cid in relevant_ids)
        proposals.append(replace(proposal, changes=changes, requirements=requirements,
            replacement=replacement, dependencies=dependencies,
            resolves_blocked=tuple(cid for cid in proposal.resolves_blocked if cid in owners)))
    relevant_disruptions = tuple(d for d in state["incoming_disruptions"]
                                 if set(d.affected_commitments) & owners)
    return {"event_id": state["event_id"], "revision": state["revision"],
        "event": visible_event, "participants": {k: participant for k in owners},
        "accepted_plan": visible_plan,
        "blocked_commitments": tuple(sorted(set(state["blocked_commitments"]) & owners)),
        "incoming_disruptions": relevant_disruptions, "proposals": tuple(proposals),
        "valid_approvals": {p.proposal_id: tuple(x for x in state["valid_approvals"].get(p.proposal_id, ())
                                                   if x == participant) for p in proposals},
        "approvals": {p.proposal_id: tuple(x for x in state["approvals"].get(p.proposal_id, ())
                                            if x == participant) for p in proposals},
        "approvals_requiring_reconsideration": {p.proposal_id: tuple(
            x for x in state["approvals_requiring_reconsideration"].get(p.proposal_id, ())
            if x == participant) for p in proposals}}


def handle(request, processor):
    """Process one API Gateway HTTP API event; caller supplies trusted processor."""
    try:
        claims, scopes = _claims(request)
        method = request.get("requestContext", {}).get("http", {}).get("method", "")
        path = request.get("rawPath", "")
        if path == "/events" and method == "POST":
            if "pursuit/write" not in scopes:
                raise PermissionError("pursuit/write scope required")
            body = _body(request)
            event_id = body.get("event_id") or f"event-{secrets.token_urlsafe(18)}"
            if not isinstance(event_id, str) or not EVENT_ID.fullmatch(event_id):
                raise ValueError("event_id must contain 1 to 80 letters, digits, underscores, or hyphens")
            command = {"type": "create_event", "event": _event(body["event"]),
                       "participants": body["participants"],
                       "memberships": {claims["sub"]: {"role": "COORDINATOR", "participant": None}}}
            return _command(processor, event_id, request, command, 201, claims["sub"])

        params = request.get("pathParameters") or {}
        event_id = params.get("eventId")
        if not event_id or not EVENT_ID.fullmatch(event_id):
            raise ValueError("valid eventId path parameter required")
        route = request.get("routeKey", "")
        if route == "POST /events/{eventId}/invitations/accept":
            if "pursuit/write" not in scopes:
                raise PermissionError("pursuit/write scope required")
            token = _body(request).get("token")
            if not isinstance(token, str) or not 32 <= len(token) <= 128:
                raise ValueError("invitation link is invalid")
            digest = hashlib.sha256(token.encode("ascii", errors="strict")).hexdigest()
            return _command(processor,event_id,request,{"type":"redeem_invitation",
                "token_digest":digest},actor_sub=claims["sub"])
        if method == "GET" and path == f"/events/{event_id}":
            if "pursuit/read" not in scopes:
                raise PermissionError("pursuit/read scope required")
            state = processor.read(event_id)
            member = _membership(state, claims["sub"])
            view = state if member["role"] == "COORDINATOR" else _participant_view(state, member["participant"])
            return _reply(200, _plain(view))

        if route == "POST /events/{eventId}/invitations":
            if "pursuit/write" not in scopes:
                raise PermissionError("pursuit/write scope required")
            state = processor.read(event_id)
            member = _membership(state, claims["sub"])
            if member.get("role") != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            body = _body(request)
            participant = body.get("participant")
            if not isinstance(participant, str) or participant not in set(state["participants"].values()):
                raise ValueError("choose a participant assigned to this event")
            origin = os.environ.get("PURSUIT_FRONTEND_ORIGIN", "").rstrip("/")
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", origin):
                raise RuntimeError("a trusted HTTPS frontend origin is required to create invitations")
            ttl = body.get("expires_in_seconds", 86400)
            if isinstance(ttl, bool) or not isinstance(ttl, int) or not 300 <= ttl <= 604800:
                raise ValueError("invitation validity must be between five minutes and seven days")
            token = secrets.token_urlsafe(32)
            result = _command(processor,event_id,request,{"type":"issue_invitation",
                "participant":participant,"token_digest":hashlib.sha256(token.encode("ascii")).hexdigest(),
                "expires_at_epoch":int(time.time())+ttl},actor_sub=claims["sub"])
            if result.get("statusCode", 500) < 300:
                data = json.loads(result["body"])
                data["invitation_url"] = f"{origin}/participant.html?event={event_id}#invite={token}"
                return _reply(result["statusCode"], data)
            return result

        if method == "GET" and path == f"/events/{event_id}/whatsapp/drafts":
            if "pursuit/read" not in scopes:
                raise PermissionError("pursuit/read scope required")
            state = processor.read(event_id)
            member = _membership(state, claims["sub"])
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            return _reply(200, {"event_id": event_id, "revision": state["revision"],
                "drafts": _plain(state["whatsapp_drafts"])})

        if "pursuit/write" not in scopes:
            raise PermissionError("pursuit/write scope required")
        state = processor.read(event_id)
        member = _membership(state, claims["sub"])
        body = _body(request)
        if route in ("POST /events/{eventId}/disruption-drafts/preview",
                     "POST /events/{eventId}/disruption-drafts"):
            from .disruption_language import interpret_event_message
            if (route.endswith("/disruption-drafts") and body.get("expected_revision") is not None
                    and body.get("expected_revision") != state["revision"]):
                return _reply(409, {"status": "STALE_DRAFT",
                    "error": "event changed after this report was reviewed; review the current state and try again",
                    "revision": state["revision"]})
            participant = member.get("participant") if member["role"] == "PARTICIPANT" else None
            interpretation = interpret_event_message(state, body.get("message"),
                state["revision"], participant=participant)
            if route.endswith("/preview"):
                return _reply(200, _plain(interpretation))
            if member["role"] != "PARTICIPANT":
                raise PermissionError("only an assigned participant can send a disruption report")
            if interpretation.get("decision") != "DRAFT":
                return _reply(200, _plain(interpretation))
            draft_id = str(uuid4())
            command = {"type": "submit_participant_report", "draft_id": draft_id,
                "message": body["message"], "participant": member["participant"],
                "target": interpretation["target"], "target_kind": interpretation["target_kind"],
                "expected_revision": interpretation["based_on_revision"],
                "disruption": interpretation["disruption"]}
            result = _command(processor, event_id, request, command, actor_sub=claims["sub"])
            if result.get("statusCode") < 300:
                parsed = json.loads(result["body"])
                parsed.update({"decision": "SUBMITTED", "draft": _plain(interpretation["disruption"]),
                               "based_on_revision": state["revision"]})
                result["body"] = json.dumps(parsed, separators=(",", ":"))
            return result
        elif route == "POST /events/{eventId}/members":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            if body.get("role") != "PARTICIPANT":
                raise PermissionError("event coordinators cannot grant coordinator access to another identity")
            number = body.get("whatsapp_number")
            if number is not None and (not isinstance(number, str) or not WHATSAPP_E164.fullmatch(number)):
                raise ValueError("whatsapp_number must be E.164 format, for example +15555550123")
            command = {"type": "assign_member", "subject": body["subject"],
                       "role": body["role"], "participant": body.get("participant")}
            if "whatsapp_number" in body:
                command["whatsapp_number"] = number
        elif route == "POST /events/{eventId}/disruptions":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            command = {"type": "record_disruption", "disruption": _disruption(body["disruption"])}
            if "expected_revision" in body:
                command["expected_revision"] = body["expected_revision"]
        elif route == "POST /events/{eventId}/proposals":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            command = {"type": "generate_proposal", "proposal_id": body["proposal_id"],
                       "search_bound": _search_bound(body),
                       "approval_ttl_seconds": int(body.get("approval_ttl_seconds", 3600))}
        elif route in ("POST /events/{eventId}/proposals/{proposalId}/decision",
                       "POST /events/{eventId}/proposals/{proposalId}/activate"):
            proposal_id = (request.get("pathParameters") or {}).get("proposalId")
            if route.endswith("/activate"):
                if member["role"] != "COORDINATOR":
                    raise PermissionError("coordinator membership required")
                command = {"type": "activate", "proposal_id": proposal_id}
            else:
                if member["role"] != "PARTICIPANT":
                    raise PermissionError("participant membership required")
                decision = body.get("decision")
                if decision not in ("APPROVE", "REJECT"):
                    raise ValueError("decision must be APPROVE or REJECT")
                proposal = next((p for p in state["proposals"] if p.proposal_id == proposal_id), None)
                requirement = next((r for r in proposal.requirements
                                    if r.participant == member["participant"]), None) if proposal else None
                if requirement is None:
                    raise PermissionError("this participant has no assigned change in the proposal")
                if decision == "APPROVE":
                    command = {"type": "approve", "proposal_id": proposal_id,
                        "participant": member["participant"], "content_hash": requirement.content_hash,
                        "identity_mode": "COGNITO_AUTHENTICATED"}
                else:
                    command = {"type": "reject_proposal", "proposal_id": proposal_id,
                        "participant": member["participant"], "identity_mode": "COGNITO_AUTHENTICATED"}
        elif route == "POST /events/{eventId}/whatsapp/drafts/{draftId}/confirm":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            command = {"type": "confirm_whatsapp_draft",
                       "draft_id": (request.get("pathParameters") or {}).get("draftId")}
        elif route == "POST /events/{eventId}/whatsapp/drafts/{draftId}/reject":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            command = {"type": "reject_whatsapp_draft",
                       "draft_id": (request.get("pathParameters") or {}).get("draftId")}
        else:
            return _reply(404, {"error": "route not found"})
        return _command(processor, event_id, request, command, actor_sub=claims["sub"])
    except EventNotFound as exc:
        return _reply(404, {"error": str(exc)})
    except PermissionError as exc:
        status = 503 if "must be configured" in str(exc) else 403
        return _reply(status, {"error": str(exc)})
    except RuntimeError as exc:
        return _reply(503, {"error": str(exc)})
    except (ValueError, KeyError, json.JSONDecodeError) as exc:
        return _reply(400, {"error": str(exc)})
    except CommandError as exc:
        return _reply(409, {"error": str(exc)})
    except Exception:
        return _reply(500, {"error": "request could not be completed"})


def _command(processor, event_id, request, command, success_status=200, actor_sub=None):
    headers = {str(k).lower(): v for k, v in request.get("headers", {}).items()}
    command_id = headers.get("idempotency-key")
    if not command_id or len(command_id) > 128:
        return _reply(400, {"error": "Idempotency-Key header required (max 128 characters)"})
    if actor_sub is not None:
        command = {**command, "_authenticated_subject": actor_sub}
    if command.get("type") == "assign_member" and command.get("whatsapp_number"):
        existing = processor.repository.find_whatsapp(command["whatsapp_number"])
        expected = (event_id, command["subject"], command["participant"])
        if existing is not None and existing != expected:
            return _reply(409, {"error": "WhatsApp number is already registered to another event participant"})
    try:
        result = processor.execute(event_id, command_id, command)
    except CommandError as exc:
        return _reply(409, {"error": str(exc)})
    if result.get("status") == "REJECTED":
        return _reply(409, result)
    return _reply(success_status, _plain(result))
