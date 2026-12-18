"""Private AWS Lambda command adapter; decisions remain in pursuit_commands."""

import json
from hashlib import sha256
import datetime
import os

import boto3

from pursuit_commands import CommandProcessor, EventNotFound
from pursuit_repository import DynamoDBRepository, encode, decode


def handler(event, context):
    if not isinstance(event, dict) or not event.get("event_id"):
        raise ValueError("event_id is required")
    table = os.environ["PURSUIT_TABLE"]
    repository = DynamoDBRepository(boto3.client("dynamodb"), table)
    processor = CommandProcessor(repository)
    if event.get("type") == "read_event":
        try:
            result = processor.read(event["event_id"])
        except EventNotFound:
            return {"status": "NOT_FOUND", "event_id": event["event_id"]}
        return json.loads(json.dumps(encode(result), separators=(",", ":")))
    command_id = event.get("command_id")
    command = decode(event.get("command", {}))
    result = processor.execute(event["event_id"], command_id, command)
    if command.get("type") == "generate_proposal" and result.get("status") == "PROPOSED":
        state = processor.read(event["event_id"])
        proposal_id = command["proposal_id"]
        proposal = next((p for p in state["proposals"] if p.proposal_id == proposal_id), None)
        machine_arn = os.environ.get("PURSUIT_EXPIRY_STATE_MACHINE_ARN")
        if proposal is None:
            result = {**result, "workflow_status": "START_FAILED"}
        elif proposal.state.value != "PROPOSED":
            result = {**result, "workflow_status": "SUPERSEDED"}
        else:
            if proposal.expires_at_epoch is None:
                workflow_status = "START_FAILED"
                print(f"proposal {event['event_id']}/{proposal_id} has no persisted expiry deadline")
            elif not machine_arn:
                workflow_status = "NOT_CONFIGURED"
            else:
                token = sha256(f"{event['event_id']}:{proposal_id}:{proposal.generation}".encode()).hexdigest()[:32]
                name = f"pursuit-{token}"
                expiry = datetime.datetime.fromtimestamp(proposal.expires_at_epoch, datetime.timezone.utc).isoformat().replace("+00:00", "Z")
                payload = {"event_id": event["event_id"], "proposal_id": proposal_id,
                           "generation": proposal.generation, "deadline": expiry}
                try:
                    boto3.client("stepfunctions").start_execution(
                        stateMachineArn=machine_arn, name=name,
                        input=json.dumps(payload, sort_keys=True, separators=(",", ":")))
                    workflow_status = "RUNNING"
                except Exception as exc:
                    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
                    workflow_status = "ALREADY_EXISTS" if code == "ExecutionAlreadyExists" else "START_FAILED"
                    if workflow_status == "START_FAILED":
                        print(f"proposal expiry workflow start failed for {event['event_id']}/{proposal_id}: {type(exc).__name__}")
            try:
                processor.execute(event["event_id"], f"workflow-status-{proposal_id}-{workflow_status}",
                                  {"type": "set_workflow_status", "proposal_id": proposal_id,
                                   "status": workflow_status})
            except Exception as exc:
                # The command response and Lambda log expose this transition failure.
                workflow_status = "START_FAILED"
                print(f"proposal workflow status persistence failed for {event['event_id']}/{proposal_id}: {type(exc).__name__}")
            result = {**result, "workflow_status": workflow_status,
                      "revision": processor.read(event["event_id"])["revision"]}
    return result
