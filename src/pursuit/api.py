"""Allow-listed HTTP API boundary for API Gateway Cognito JWT events."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass, replace
from enum import Enum
import json
import os
import re
import time
from uuid import uuid4

from . import core as core
from . import recovery as recovery
from .commands import CommandError, EventNotFound, MAX_SEARCH_BOUND
from .repository import decode


EVENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
COORDINATOR_GROUP = "pursuit-coordinators"
PARTICIPANT_GROUP = "pursuit-participants"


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


def _groups(claims):
    value = claims.get("cognito:groups", ())
    if isinstance(value, str):
        return set(value.strip("[]").replace('"', "").replace("'", "").split(","))
    return set(value or ())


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


def _check_role_group(membership, claims):
    groups = _groups(claims)
    role = membership.get("role")
    expected = COORDINATOR_GROUP if role == "COORDINATOR" else PARTICIPANT_GROUP
    if role not in ("COORDINATOR", "PARTICIPANT") or expected not in groups:
        raise PermissionError("current Cognito group does not authorize this event role")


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
            if "pursuit/write" not in scopes or COORDINATOR_GROUP not in _groups(claims):
                raise PermissionError("event creation requires coordinator authorization")
            body = _body(request)
            event_id = body.get("event_id", "")
            if not EVENT_ID.fullmatch(event_id):
                raise ValueError("event_id must contain 1 to 80 letters, digits, underscores, or hyphens")
            command = {"type": "create_event", "event": _event(body["event"]),
                       "participants": body["participants"],
                       "memberships": {claims["sub"]: {"role": "COORDINATOR", "participant": None}}}
            return _command(processor, event_id, request, command, 201, claims["sub"])

        params = request.get("pathParameters") or {}
        event_id = params.get("eventId")
        if not event_id or not EVENT_ID.fullmatch(event_id):
            raise ValueError("valid eventId path parameter required")
        if method == "GET" and path == f"/events/{event_id}":
            if "pursuit/read" not in scopes:
                raise PermissionError("pursuit/read scope required")
            state = processor.read(event_id)
            member = _membership(state, claims["sub"])
            _check_role_group(member, claims)
            view = state if member["role"] == "COORDINATOR" else _participant_view(state, member["participant"])
            return _reply(200, _plain(view))

        if "pursuit/write" not in scopes:
            raise PermissionError("pursuit/write scope required")
        state = processor.read(event_id)
        member = _membership(state, claims["sub"])
        _check_role_group(member, claims)
        body = _body(request)
        route = request.get("routeKey", "")
        if route == "POST /events/{eventId}/members":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            command = {"type": "assign_member", "subject": body["subject"],
                       "role": body["role"], "participant": body.get("participant")}
        elif route == "POST /events/{eventId}/disruptions":
            if member["role"] != "COORDINATOR":
                raise PermissionError("coordinator membership required")
            command = {"type": "record_disruption", "disruption": _disruption(body["disruption"])}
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
    try:
        result = processor.execute(event_id, command_id, command)
    except CommandError as exc:
        return _reply(409, {"error": str(exc)})
    if result.get("status") == "REJECTED":
        return _reply(409, result)
    return _reply(success_status, _plain(result))
