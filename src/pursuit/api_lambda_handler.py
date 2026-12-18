"""Cognito-protected HTTP adapter, deployed separately from workflow commands."""

import os
import json
import hashlib
import datetime

import boto3

from .api import handle
from .commands import CommandProcessor
from .repository import DynamoDBRepository


def handler(event, context):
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

