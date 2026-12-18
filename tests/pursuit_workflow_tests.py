"""Focused local checks for persisted proposal deadlines and expiry races."""

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pursuit_core as core
import pursuit_recovery as recovery
from pursuit_repository import decode, encode
from pursuit_repository import InMemoryRepository
from pursuit_commands import CommandProcessor
try:
    import pursuit_lambda
    from pursuit import api_lambda_handler
except ModuleNotFoundError as error:
    if error.name != "boto3":
        raise
    sys.modules["boto3"] = SimpleNamespace(client=lambda service: None)
    import pursuit_lambda
    from pursuit import api_lambda_handler
from pursuit_recovery_demo import approval_invalidation_sweep


def make_store(expiry=100):
    event = core.Event("deadline-check", (
        core.Activity("pickup", 2, 0, (0, 10)),
        core.Activity("portraits", 2, 2, (2, 12), deps=("pickup",)),
    ))
    plan = recovery.plan_from_core(event, core.initial_plan(event),
                                   {"pickup": "shuttle", "portraits": "photo"})
    store = recovery.RecoveryStore(plan, {"shuttle", "photo"}, event=event)
    store.observe(recovery.ObservedDisruption("late", "observed:pickup", 2,
        ("pickup", "portraits"), actual_start=3, commitment_id="pickup"))
    proposal = store.create_proposal("p1", {"pickup": 3, "portraits": 5}, expires_at_epoch=expiry)
    return store, proposal


def test_approval_deadline_and_expiry():
    store, proposal = make_store()
    assert proposal.expires_at_epoch == 100
    with patch("pursuit_recovery.time.time", return_value=99):
        for req in proposal.requirements:
            store.approve(proposal.proposal_id, req.participant, req.content_hash)
    with patch("pursuit_recovery.time.time", return_value=100):
        try:
            store.activate(proposal.proposal_id)
            raise AssertionError("activation at the deadline must be refused")
        except recovery.RecoveryError as exc:
            assert "deadline" in str(exc)
        assert store.expire_proposal("p1", proposal.generation)
    assert store.proposals["p1"].state is recovery.ProposalState.EXPIRED


def test_late_approval_rejected():
    store, proposal = make_store()
    req = proposal.requirements[0]
    with patch("pursuit_recovery.time.time", return_value=100):
        try:
            store.approve("p1", req.participant, req.content_hash)
            raise AssertionError("approval at deadline must be refused")
        except recovery.RecoveryError as exc:
            assert "deadline" in str(exc)


def test_superseded_workflow_is_harmless_and_deadline_persists():
    store, old = make_store()
    snapshot = encode({"proposal": old})
    restored = decode(json.loads(json.dumps(snapshot)))
    assert restored["proposal"].expires_at_epoch == 100
    store.observe(recovery.ObservedDisruption("again", "observed:pickup", 3,
        ("pickup",), actual_start=4, commitment_id="pickup"))
    with patch("pursuit_recovery.time.time", return_value=101):
        assert not store.expire_proposal("p1", old.generation)
    assert store.proposals["p1"].state is recovery.ProposalState.SUPERSEDED


def test_step_functions_definition_has_deadline_and_guarded_expiry():
    definition = json.loads(Path("aws/proposal-expiry.asl.json").read_text(encoding="utf-8"))
    wait = definition["States"]["WaitForDeadline"]
    expire = definition["States"]["ExpireProposal"]
    assert wait["TimestampPath"] == "$.deadline"
    assert expire["Parameters"]["Payload"]["command"]["type"] == "expire_proposal"
    assert "expected_generation.$" in expire["Parameters"]["Payload"]["command"]
    assert expire["Retry"][0]["MaxAttempts"] <= 3


def test_lambda_package_script_contains_every_local_runtime_module():
    script = Path("aws/deploy.ps1").read_text(encoding="utf-8")
    source = Path("src/pursuit")
    for module in ("core.py", "recovery.py", "repository.py", "commands.py", "lambda_handler.py"):
        assert (source / module).is_file()
    command_package = Path("aws/package_command_lambda.ps1").read_text(encoding="utf-8")
    assert "src/pursuit" in command_package and "pursuit_lambda.py" in command_package
    api_package = Path("aws/package_authenticated_api.ps1").read_text(encoding="utf-8")
    assert "src/pursuit" in api_package and "pursuit_api_lambda.py" in api_package
    assert "dynamodb:TransactWriteItems" not in script
    verifier = Path("aws/verify.ps1").read_text(encoding="utf-8")
    assert "$_[2]" not in verifier
    assert verifier.count("$jobInfo.output_path") == 3


def test_three_policy_assumption_sweep():
    for affected in (0, 1, 2, 3):
        rows = approval_invalidation_sweep(3, affected)
        assert all(row["initial_approval_requests"] == 3 for row in rows.values())
        assert rows["whole"]["additional_approval_requests"] == 3
        assert rows["commitment"]["additional_approval_requests"] == 0
        assert rows["commitment"]["retained_with_stale_bound_assumptions"] == affected
        assert rows["commitment"]["incorrect_activation"] is bool(affected)
        assert rows["participant"]["additional_approval_requests"] == affected
        assert rows["participant"]["retained_with_stale_bound_assumptions"] == 0
        assert rows["participant"]["unnecessary_approval_requests"] == 0
        assert rows["whole"]["unnecessary_approval_requests"] == 3 - affected
        assert all(row["hard_constraint_violations"] == 0 and row["activation"] == "SUCCESS"
                   for row in rows.values())


def test_direct_changed_commitment_equalizes_content_and_dependency_policy():
    outcomes = {}
    for scope in ("whole", "commitment", "participant"):
        acts = tuple(core.Activity(f"slot{i}", 1, i * 10, (i * 10, i * 10 + 5)) for i in range(3))
        event = core.Event("direct-content-change", acts)
        owners = {f"slot{i}": f"person{i}" for i in range(3)}
        plan = recovery.plan_from_core(event, core.initial_plan(event), owners)
        store = recovery.RecoveryStore(plan, set(owners.values()), event=event, approval_scope=scope)
        first_starts = {f"slot{i}": i * 10 + 1 for i in range(3)}
        store.observe(recovery.ObservedDisruption("first", "arrival", 1, tuple(owners), 1, commitment_id="slot0"))
        first = store.create_proposal("first", first_starts)
        for req in first.requirements:
            store.approve("first", req.participant, req.content_hash)
        second_starts = dict(first_starts)
        second_starts["slot2"] += 1
        store.observe(recovery.ObservedDisruption("direct", "observed:slot2", 1, ("slot2",),
                                                   second_starts["slot2"], commitment_id="slot2"))
        second = store.create_proposal("second", second_starts)
        missing = store.missing_approvals("second")
        for req in second.requirements:
            if req.participant in missing:
                store.approve("second", req.participant, req.content_hash)
        store.activate("second")
        outcomes[scope] = len(missing)
    assert outcomes == {"whole": 3, "commitment": 1, "participant": 1}


def test_command_processor_persists_deadline_and_rejects_late_activation():
    event = core.Event("processor-deadline", (
        core.Activity("pickup", 2, 0, (0, 10), core.State.ACCEPTED),
        core.Activity("portraits", 2, 2, (2, 12), core.State.ACCEPTED, deps=("pickup",)),
    ))
    owners = {"pickup": "shuttle", "portraits": "photo"}
    processor = CommandProcessor(InMemoryRepository())
    assert processor.execute("e", "create", {"type": "create_event", "event": event,
        "participants": owners})["status"] == "CREATED"
    disruption = recovery.ObservedDisruption("late", "observed:pickup", 2,
        ("pickup", "portraits"), actual_start=3, commitment_id="pickup")
    processor.execute("e", "disrupt", {"type": "record_disruption", "disruption": disruption})
    with patch("pursuit_commands.time.time", return_value=100):
        generated = processor.execute("e", "propose", {"type": "generate_proposal",
            "proposal_id": "expiry", "expires_at_epoch": 101, "search_bound": 5000})
    assert generated["status"] == "PROPOSED" and generated["expires_at_epoch"] == 101
    state = processor.read("e")
    proposal = next(p for p in state["proposals"] if p.proposal_id == "expiry")
    with patch("pursuit_recovery.time.time", return_value=100):
        for req in proposal.requirements:
            processor.execute("e", f"approve-{req.participant}", {"type": "approve",
                "proposal_id": "expiry", "participant": req.participant,
                "content_hash": req.content_hash, "identity_mode": "SIMULATED_PARTICIPANT"})
    before = processor.read("e")
    with patch("pursuit_commands.time.time", return_value=101):
        expired_read = processor.read("e")
        result = processor.execute("e", "activate-late", {"type": "activate", "proposal_id": "expiry"})
    assert next(p for p in expired_read["proposals"] if p.proposal_id == "expiry").state is recovery.ProposalState.EXPIRED
    assert expired_read["valid_approvals"]["expiry"] == ()
    assert result["status"] == "REJECTED" and "deadline" in result["reason"]
    assert processor.read("e")["accepted_plan"].version == before["accepted_plan"].version


def test_shared_resource_change_invalidates_transitively_dependent_approval():
    event = core.Event("transitive-resource", (
        core.Activity("root", 1, 0, (0, 5), core.State.ACCEPTED, resources=("crew",)),
        core.Activity("middle", 1, 2, (2, 8), core.State.ACCEPTED, deps=("root",)),
        core.Activity("leaf", 1, 4, (4, 9), core.State.ACCEPTED, deps=("middle",)),
        core.Activity("shared", 1, 7, (7, 12), core.State.ACCEPTED, resources=("crew",)),
    ), resource_windows=(("crew", 0, 10),))
    owners = {"root": "vendor-a", "middle": "planner", "leaf": "photographer", "shared": "vendor-b"}
    plan = recovery.plan_from_core(event, core.initial_plan(event), owners)
    store = recovery.RecoveryStore(plan, set(owners.values()), event=event)
    store.observe(recovery.ObservedDisruption("crew-cut-1", "resource:crew", 2, (),
        resource_windows=(("crew", 0, 9),)))
    starts = {"root": 0, "middle": 2, "leaf": 5, "shared": 7}
    first = store.create_proposal("one", starts)
    requirement = next(req for req in first.requirements if req.participant == "photographer")
    assert ("resource:crew", 2) in requirement.assumptions
    store.approve("one", requirement.participant, requirement.content_hash)
    store.observe(recovery.ObservedDisruption("crew-cut-2", "resource:crew", 3, (),
        resource_windows=(("crew", 0, 8),)))
    second = store.create_proposal("two", starts)
    assert not store.approvals["two"]
    assert "photographer" in store.missing_approvals("two")


def test_lambda_starts_deterministic_expiry_workflow_once_per_proposal():
    repo = InMemoryRepository()
    started = []

    class StepFunctions:
        def start_execution(self, **kwargs):
            started.append(kwargs)
            return {"executionArn": "local-simulation"}

    event = core.Event("workflow-adapter", (
        core.Activity("pickup", 2, 0, (0, 10), core.State.ACCEPTED),
        core.Activity("portraits", 2, 2, (2, 12), core.State.ACCEPTED, deps=("pickup",)),
    ))
    owners = {"pickup": "shuttle", "portraits": "photo"}
    with patch.dict(os.environ, {"PURSUIT_TABLE": "local-test", "PURSUIT_EXPIRY_STATE_MACHINE_ARN": "arn:local:workflow"}), \
         patch.object(pursuit_lambda, "DynamoDBRepository", side_effect=lambda client, table: repo), \
         patch.object(pursuit_lambda.boto3, "client", side_effect=lambda service: StepFunctions() if service == "stepfunctions" else object()):
        created = pursuit_lambda.handler({"event_id": "wf", "command_id": "create",
            "command": {"type": "create_event", "event": encode(event), "participants": owners}}, None)
        assert created["status"] == "CREATED"
        observed = recovery.ObservedDisruption("late", "observed:pickup", 2,
            ("pickup", "portraits"), actual_start=3, commitment_id="pickup")
        pursuit_lambda.handler({"event_id": "wf", "command_id": "disrupt",
            "command": encode({"type": "record_disruption", "disruption": observed})}, None)
        request = {"event_id": "wf", "command_id": "propose",
            "command": {"type": "generate_proposal", "proposal_id": "p", "search_bound": 5000}}
        result = pursuit_lambda.handler(request, None)
        revision = result["revision"]
        replay = pursuit_lambda.handler(request, None)
        assert result["workflow_status"] == "RUNNING"
        assert replay["workflow_status"] == "RUNNING"
        assert len(started) == 2
        assert started[0]["name"] == started[1]["name"]
        assert started[0]["input"] == started[1]["input"]
        assert replay["revision"] == revision
        processor_state = CommandProcessor(repo).read("wf")
        assert processor_state
        proposal = next(p for p in processor_state["proposals"] if p.proposal_id == "p")
        assert proposal.workflow_status == "RUNNING" and proposal.expires_at_epoch is not None


def test_workflow_start_failure_is_returned_and_persisted():
    repo = InMemoryRepository()

    class Denied(Exception):
        response = {"Error": {"Code": "AccessDeniedException"}}

    class StepFunctions:
        def start_execution(self, **kwargs):
            raise Denied("simulated permission failure")

    event = core.Event("workflow-start-failure", (
        core.Activity("pickup", 2, 0, (0, 10), core.State.ACCEPTED),
        core.Activity("portraits", 2, 2, (2, 12), core.State.ACCEPTED, deps=("pickup",)),
    ))
    owners = {"pickup": "shuttle", "portraits": "photo"}
    with patch.dict(os.environ, {"PURSUIT_TABLE": "local-test", "PURSUIT_EXPIRY_STATE_MACHINE_ARN": "arn:local:workflow"}), \
         patch.object(pursuit_lambda, "DynamoDBRepository", side_effect=lambda client, table: repo), \
         patch.object(pursuit_lambda.boto3, "client", side_effect=lambda service: StepFunctions() if service == "stepfunctions" else object()):
        pursuit_lambda.handler({"event_id": "wf-fail", "command_id": "create",
            "command": {"type": "create_event", "event": encode(event), "participants": owners}}, None)
        observed = recovery.ObservedDisruption("late", "observed:pickup", 2,
            ("pickup", "portraits"), actual_start=3, commitment_id="pickup")
        pursuit_lambda.handler({"event_id": "wf-fail", "command_id": "disrupt",
            "command": encode({"type": "record_disruption", "disruption": observed})}, None)
        result = pursuit_lambda.handler({"event_id": "wf-fail", "command_id": "propose",
            "command": {"type": "generate_proposal", "proposal_id": "p-fail", "search_bound": 5000}}, None)
        state = CommandProcessor(repo).read("wf-fail")
    assert result["workflow_status"] == "START_FAILED"
    assert next(p for p in state["proposals"] if p.proposal_id == "p-fail").workflow_status == "START_FAILED"


def test_authenticated_api_proposal_starts_existing_expiry_workflow():
    repo = InMemoryRepository()
    starts = []
    class StepFunctions:
        def start_execution(self, **request):
            starts.append(request)
            return {"executionArn": "local-only"}
    subject = "coordinator-subject"
    claims = {"iss": "https://issuer.test/pool", "client_id": "public-client",
        "token_use": "access", "sub": subject, "exp": str(int(time.time()) + 3600),
        "nbf": "0", "cognito:groups": "pursuit-coordinators"}
    def request(method, route, path, body, key, event_id=None):
        return {"rawPath": path, "routeKey": route,
            "pathParameters": ({"eventId": event_id} if event_id else {}),
            "headers": {"Idempotency-Key": key}, "body": json.dumps(body),
            "requestContext": {"http": {"method": method}, "authorizer": {"jwt": {
                "claims": claims, "scopes": ["pursuit/read", "pursuit/write"]}}}}
    event_id = "api-workflow"
    event = {"name":"API-created proposal","activities":[{"name":"pickup","duration":2,
        "start":0,"window":[0,10],"state":"ACCEPTED","deps":[],"resources":[],"alternatives":[]}],
        "resource_windows":[]}
    with patch.dict(os.environ, {"PURSUIT_TABLE":"local-test",
        "PURSUIT_COGNITO_ISSUER":"https://issuer.test/pool", "PURSUIT_COGNITO_CLIENT_ID":"public-client",
        "PURSUIT_EXPIRY_STATE_MACHINE_ARN":"arn:local:proposal-expiry"}), \
        patch.object(api_lambda_handler, "DynamoDBRepository", side_effect=lambda client, table: repo), \
        patch.object(api_lambda_handler.boto3, "client",
            side_effect=lambda service: StepFunctions() if service == "stepfunctions" else object()):
        created = api_lambda_handler.handler(request("POST", "POST /events", "/events",
            {"event_id":event_id,"event":event,"participants":{"pickup":"driver"}}, "create"), None)
        assert json.loads(created["body"])["status"] == "CREATED"
        change = {"disruption_id":"late","assumption":"observed:pickup","version":1,
            "affected_commitments":["pickup"],"actual_start":3,"commitment_id":"pickup"}
        disrupted = api_lambda_handler.handler(request("POST", "POST /events/{eventId}/disruptions",
            f"/events/{event_id}/disruptions", {"disruption":change}, "disrupt", event_id), None)
        assert disrupted["statusCode"] == 200
        proposal_event = request("POST", "POST /events/{eventId}/proposals",
            f"/events/{event_id}/proposals", {"proposal_id":"api-p1","search_bound":5000,
            "approval_ttl_seconds":3600}, "propose", event_id)
        proposed = api_lambda_handler.handler(proposal_event, None)
        body = json.loads(proposed["body"])
        assert body["status"] == "PROPOSED" and body["workflow_status"] == "RUNNING"
        replay = api_lambda_handler.handler(proposal_event, None)
        replay_body = json.loads(replay["body"])
        assert len(starts) == 2 and starts[0]["name"] == starts[1]["name"]
        assert starts[0]["stateMachineArn"] == "arn:local:proposal-expiry"
        assert replay_body["workflow_status"] in ("RUNNING", "ALREADY_EXISTS")
        state = CommandProcessor(repo).read(event_id)
        proposal = next(item for item in state["proposals"] if item.proposal_id == "api-p1")
        assert proposal.workflow_status in ("RUNNING", "ALREADY_EXISTS")


def test_authenticated_api_stack_scopes_routes_and_expiry_permission():
    template = Path("aws/authenticated-api.yaml").read_text(encoding="utf-8")
    assert template.count("AuthorizationType: JWT") == 7
    assert "ExpiryStateMachineArn" in template
    assert "states:StartExecution" in template
    assert "PURSUIT_EXPIRY_STATE_MACHINE_ARN" in template
    assert "Resource: !Ref ExpiryStateMachineArn" in template
    assert "GenerateSecret: false" in template


if __name__ == "__main__":
    for test in (test_approval_deadline_and_expiry, test_late_approval_rejected,
                 test_superseded_workflow_is_harmless_and_deadline_persists,
                 test_step_functions_definition_has_deadline_and_guarded_expiry,
                 test_lambda_package_script_contains_every_local_runtime_module,
                 test_three_policy_assumption_sweep,
                 test_direct_changed_commitment_equalizes_content_and_dependency_policy,
                 test_command_processor_persists_deadline_and_rejects_late_activation,
                 test_lambda_starts_deterministic_expiry_workflow_once_per_proposal,
                 test_workflow_start_failure_is_returned_and_persisted,
                 test_authenticated_api_proposal_starts_existing_expiry_workflow,
                 test_authenticated_api_stack_scopes_routes_and_expiry_permission,
                 test_shared_resource_change_invalidates_transitively_dependent_approval):
        test()
        print(f"PASS {test.__name__}")
