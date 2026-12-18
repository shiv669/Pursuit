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
    response = handle(event, processor)
    if response.get("statusCode") != 200:
        return response
    try:
        body = json.loads(response.get("body", "{}"))
    except (TypeError, json.JSONDecodeError):
        return response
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
    if body.get("workflow_status"):
        print(json.dumps({"component": "pursuit.workflow", "request_id": record["request_id"],
            "event_id": event_id, "proposal_id": record["proposal_id"],
            "workflow_status": body["workflow_status"]}, separators=(",", ":"), sort_keys=True))
    return response

