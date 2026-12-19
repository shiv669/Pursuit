"""Cognito-protected HTTP adapter, deployed separately from workflow commands."""

import os
import json
import hashlib
import datetime
import time

import boto3

from .api import handle
from .commands import CommandProcessor
from .repository import DynamoDBRepository


def _process(event, context):
    repository = DynamoDBRepository(boto3.client("dynamodb"), os.environ["PURSUIT_TABLE"])
    processor = CommandProcessor(repository)
    if event.get("rawPath") == "/webhooks/twilio/whatsapp":
        from .whatsapp import handle as handle_whatsapp, load_secret
        secret = load_secret()
        repository.phone_hash_key = secret["phone_lookup_key"].encode("utf-8")
        return handle_whatsapp(event, processor, repository, secret)
    if event.get("routeKey") == "POST /events/{eventId}/members":
        try:
            member_request = json.loads(event.get("body") or "{}")
        except (TypeError, json.JSONDecodeError):
            member_request = {}
        if member_request.get("whatsapp_number"):
            from .whatsapp import load_secret
            secret = load_secret()
            repository.phone_hash_key = secret["phone_lookup_key"].encode("utf-8")
    response = handle(event, processor)
    if response.get("statusCode") != 200:
        return response
    try:
        body = json.loads(response.get("body", "{}"))
    except (TypeError, json.JSONDecodeError):
        return response
    if (event.get("routeKey") == "POST /events/{eventId}/whatsapp/drafts/{draftId}/confirm"
            and body.get("status") == "RECORDED"):
        path = event.get("pathParameters") or {}
        event_id, draft_id = path.get("eventId"), path.get("draftId", "")
        suffix = hashlib.sha256(draft_id.encode("utf-8")).hexdigest()[:24]
        recovery_result = processor.execute(event_id, f"whatsapp-recovery-{suffix}", {
            "type": "generate_proposal", "proposal_id": f"whatsapp-{suffix}"})
        body = {**recovery_result, "disruption_status": "RECORDED"}
        response["statusCode"] = 409 if recovery_result.get("status") == "REJECTED" else 200
        response["body"] = json.dumps(body, separators=(",", ":"))
    if body.get("status") != "PROPOSED" or not body.get("proposal_id"):
        return response
    event_id = ((event.get("pathParameters") or {}).get("eventId")
                or json.loads(event.get("body") or "{}").get("event_id"))
    if not event_id:
        return response
    state = processor.read(event_id)
    proposal = next((item for item in state["proposals"]
                     if item.proposal_id == body["proposal_id"]), None)
    machine_arn = os.environ.get("PURSUIT_EXPIRY_STATE_MACHINE_ARN")
    if proposal is None or proposal.state.value != "PROPOSED":
        workflow_status = "SUPERSEDED"
    elif not machine_arn or proposal.expires_at_epoch is None:
        workflow_status = "NOT_CONFIGURED" if not machine_arn else "START_FAILED"
    else:
        token = hashlib.sha256(
            f"{event_id}:{proposal.proposal_id}:{proposal.generation}".encode()).hexdigest()[:32]
        expiry = datetime.datetime.fromtimestamp(
            proposal.expires_at_epoch, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        payload = {"event_id": event_id, "proposal_id": proposal.proposal_id,
                   "generation": proposal.generation, "deadline": expiry}
        try:
            boto3.client("stepfunctions").start_execution(
                stateMachineArn=machine_arn, name=f"pursuit-{token}",
                input=json.dumps(payload, sort_keys=True, separators=(",", ":")))
            workflow_status = "RUNNING"
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
            workflow_status = "ALREADY_EXISTS" if code == "ExecutionAlreadyExists" else "START_FAILED"
            if workflow_status == "START_FAILED":
                print(f"proposal workflow start failed for {event_id}/{proposal.proposal_id}: {type(exc).__name__}")
    try:
        processor.execute(event_id, f"workflow-status-{proposal.proposal_id}-{workflow_status}",
            {"type": "set_workflow_status", "proposal_id": proposal.proposal_id,
             "status": workflow_status})
    except Exception as exc:
        workflow_status = "START_FAILED"
        print(f"proposal workflow status persistence failed for {event_id}/{proposal.proposal_id}: {type(exc).__name__}")
    body["workflow_status"] = workflow_status
    body["revision"] = processor.read(event_id)["revision"]
    response["body"] = json.dumps(body, separators=(",", ":"))
    return response


def _reason_code(body):
    text = str(body.get("reason") or body.get("error") or "").lower()
    for needle, code in (("approval", "APPROVAL_REQUIRED"), ("supersed", "SUPERSEDED"),
                         ("expir", "EXPIRED"), ("infeasible", "INFEASIBLE"),
                         ("exhaust", "SEARCH_EXHAUSTED"), ("conflict", "CONFLICT"),
                         ("conditional", "CONFLICT"), ("revision", "CONFLICT")):
        if needle in text:
            return code
    return "OTHER" if text else None


def handler(event, context):
    started = time.perf_counter()
    if event.get("rawPath") == "/webhooks/twilio/whatsapp":
        response = _process(event, context)
        print(json.dumps({"component": "pursuit.whatsapp", "request_id": getattr(context, "aws_request_id", None),
            "http_status": response.get("statusCode"),
            "duration_ms": round((time.perf_counter() - started) * 1000)}, separators=(",", ":")))
        return response
    path = event.get("pathParameters") or {}
    event_id = path.get("eventId")
    proposal_id = path.get("proposalId")
    headers = {str(k).lower(): v for k,v in (event.get("headers") or {}).items()}
    command_key = headers.get("idempotency-key")
    command_key_hash = hashlib.sha256(str(command_key).encode()).hexdigest()[:16] if command_key else None
    if not event_id:
        try:
            body = json.loads(event.get("body") or "{}")
            event_id = body.get("event_id")
            proposal_id = body.get("proposal_id")
        except (TypeError, json.JSONDecodeError):
            pass
    response = _process(event, context)
    try:
        body = json.loads(response.get("body") or "{}")
    except (TypeError, json.JSONDecodeError):
        body = {}
    proposals = body.get("proposals", ())
    valid = body.get("valid_approvals", {})
    reconsider = body.get("approvals_requiring_reconsideration", {})
    required_count = len(body.get("required_approvals", ())) or sum(
        len(proposal.get("requirements", ())) for proposal in proposals)
    record = {"component": "pursuit.api", "request_id": getattr(context, "aws_request_id", None),
              "event_id": event_id, "proposal_id": body.get("proposal_id", proposal_id),
              "http_status": response.get("statusCode"), "outcome": body.get("status"),
              "reason_code": _reason_code(body), "revision": body.get("revision"),
              "valid_approval_count": sum(len(v) for v in valid.values()),
              "reconsideration_count": sum(len(v) for v in reconsider.values()),
              "required_approval_count": required_count,
              "changed_commitment_count": len(body.get("changes", ())),
              "command_key_hash": command_key_hash,
              "duration_ms": round((time.perf_counter() - started) * 1000)}
    print(json.dumps(record, separators=(",", ":"), sort_keys=True))
    if (response.get("statusCode") == 200 and body.get("status") == "PROPOSED"
            and os.environ.get("PURSUIT_TWILIO_SECRET_PARAMETER")):
        try:
            body["whatsapp_delivery"] = _notify_whatsapp(event_id, body["proposal_id"])
        except Exception as exc:
            body["whatsapp_delivery"] = {"status": "FAILED", "sent": 0,
                "reason": "configuration or provider error"}
            print(json.dumps({"component": "pursuit.whatsapp_notification",
                "event_id": event_id, "proposal_id": body["proposal_id"],
                "outcome": "FAILED", "error_type": type(exc).__name__}, separators=(",", ":")))
        response["body"] = json.dumps(body, separators=(",", ":"))
    if body.get("workflow_status"):
        print(json.dumps({"component": "pursuit.workflow", "request_id": record["request_id"],
            "event_id": event_id, "proposal_id": record["proposal_id"],
            "workflow_status": body["workflow_status"]}, separators=(",", ":"), sort_keys=True))
    return response


def _notify_whatsapp(event_id, proposal_id):
    """Send one review link per participant who still owes consent."""
    from urllib.parse import urlencode
    from twilio.http.http_client import TwilioHttpClient
    from twilio.rest import Client
    repository = DynamoDBRepository(boto3.client("dynamodb"), os.environ["PURSUIT_TABLE"])
    processor = CommandProcessor(repository)
    state = processor.read(event_id)
    proposal = next((p for p in state["proposals"] if p.proposal_id == proposal_id), None)
    if proposal is None or proposal.state.value != "PROPOSED":
        return {"status": "NOT_CURRENT", "sent": 0}
    recipients = pending_whatsapp_recipients(state, proposal)
    required = {req.participant for req in proposal.requirements}
    pending = required - set(state["valid_approvals"].get(proposal_id, ()))
    delivery = {"status": "COMPLETE", "sent": 0, "failed": 0,
                "duplicate_suppressed": 0,
                "unregistered": len(pending - set(recipients))}
    if not recipients:
        return delivery
    settings = json.loads(boto3.client("ssm").get_parameter(
        Name=os.environ["PURSUIT_TWILIO_SECRET_PARAMETER"], WithDecryption=True)["Parameter"]["Value"])
    client = Client(settings["account_sid"], settings["auth_token"],
                    http_client=TwilioHttpClient(timeout=5))
    for participant, participant_recipients in recipients.items():
        for subject, phone in participant_recipients:
            if not repository.claim_notification(event_id, proposal_id,
                    f"{participant}:{subject}", proposal.generation):
                delivery["duplicate_suppressed"] += 1
                continue
            changes = [change for change in proposal.changes if change.participant == participant]
            summary = "; ".join(
                f"{c.commitment_id}: {c.before_start // 60:02d}:{c.before_start % 60:02d} to "
                f"{c.after_start // 60:02d}:{c.after_start % 60:02d}" +
                (f"; resource {c.before_resource or 'none'} to {c.after_resource or 'none'}"
                 if c.before_resource != c.after_resource else "") for c in changes)
            if len(summary) > 700:
                summary = summary[:697] + "..."
            base = os.environ["PURSUIT_PARTICIPANT_URL"]
            link = base + "?" + urlencode({"event": event_id})
            body = (f"Pursuit recovery proposal {proposal_id} needs your review. {summary}. "
                    f"Approve or decline after signing in: {link}. This link does not approve on your behalf.")
            try:
                response = client.messages.create(body=body, from_=settings["whatsapp_from"],
                    to=f"whatsapp:{phone}")
                delivery["sent"] += 1
                print(json.dumps({"component": "pursuit.whatsapp_notification", "event_id": event_id,
                    "proposal_id": proposal_id, "outcome": "SENT",
                    "message_sid_hash": hashlib.sha256(response.sid.encode()).hexdigest()[:16]}, separators=(",", ":")))
            except Exception as exc:
                delivery["failed"] += 1
                print(json.dumps({"component": "pursuit.whatsapp_notification", "event_id": event_id,
                    "proposal_id": proposal_id, "outcome": "FAILED",
                    "error_type": type(exc).__name__}, separators=(",", ":")))
    if delivery["failed"]:
        delivery["status"] = "PARTIAL"
    return delivery


def pending_whatsapp_recipients(state, proposal):
    """Map only participants who still owe a valid decision to registered numbers."""
    if proposal.state.value != "PROPOSED":
        return {}
    valid = set(state["valid_approvals"].get(proposal.proposal_id, ()))
    result = {}
    for requirement in proposal.requirements:
        participant = requirement.participant
        if participant in valid:
            continue
        people = [(subject, membership["whatsapp_number"]) for subject, membership
            in state["memberships"].items() if membership.get("role") == "PARTICIPANT"
            and membership.get("participant") == participant and membership.get("whatsapp_number")]
        if people:
            result[participant] = people
    return result

