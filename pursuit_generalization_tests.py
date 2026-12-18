"""Frozen safety cases for imported non-wedding event definitions."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pursuit_core as core
from pursuit_web import PursuitService
from pursuit_commands import CommandProcessor, EventNotFound
from pursuit_repository import InMemoryRepository
from pursuit_repository import decode


# Frozen before running the command processor:
# - a modeled no-op observation needs no approvals and may safely clear its block;
# - an inspection-window update invalidates only the inspector's approval;
# - a shared bench-window update invalidates all three users of that assumption;
# - moving an irreversible commitment is infeasible and cannot activate.
EXPECTED = {
    "no_op": {"requirements": 0, "activation": "ACTIVATED", "version": 2},
    "partial": {"retained": {"courier", "line-operator"}, "invalidated": {"inspector"}},
    "shared": {"retained": set(), "invalidated": {"bench-cutter", "mixer", "server"}},
    "resource_isolation": {"retained": {"cooler"}, "invalidated": {"cutter"}},
    "protected": {"search": "INFEASIBLE", "version": 1},
}


def activity(name, duration, start, window, state="ACCEPTED", deps=(), resources=(),
             change_prohibited=False):
    return {"name": name, "duration": duration, "start": start, "window": list(window),
            "state": state, "deps": list(deps), "resources": list(resources),
            "change_prohibited": change_prohibited}


SCENARIOS = {
    "no_op": {"name": "Signal test", "activities": [
        activity("beacon", 5, 50, (40, 70)),
        activity("watch", 3, 60, (55, 80), state="STARTED")],
        "resource_windows": [], "participants": {"beacon": "operator", "watch": "warden"}},
    "partial": {"name": "Archive loading", "activities": [
        activity("delivery", 8, 0, (0, 30)),
        activity("sort", 5, 8, (0, 35), deps=("delivery",), resources=("conveyor",)),
        activity("inspect", 4, 13, (0, 35), deps=("sort",)),
        activity("seal", 2, 40, (40, 45), state="IRREVERSIBLE")],
        "resource_windows": [["conveyor", 0, 40]],
        "participants": {"delivery": "courier", "sort": "line-operator",
                         "inspect": "inspector", "seal": "archivist"}},
    "shared": {"name": "Kitchen dispatch", "activities": [
        activity("cut", 8, 0, (0, 30), resources=("bench",)),
        activity("mix", 5, 8, (0, 35), deps=("cut",), resources=("bench",)),
        activity("serve", 6, 13, (0, 40), deps=("mix",), resources=("bench",)),
        activity("archive", 2, 45, (45, 50), state="COMPLETED")],
        "resource_windows": [["bench", 0, 50]],
        "participants": {"cut": "bench-cutter", "mix": "mixer",
                         "serve": "server", "archive": "record-keeper"}},
    "resource_isolation": {"name": "Cold room packing", "activities": [
        activity("cut", 5, 0, (0, 20), resources=("bench",)),
        activity("chill", 5, 10, (10, 30), resources=("coldroom",))],
        "resource_windows": [["bench", 0, 25], ["coldroom", 5, 35]],
        "participants": {"cut": "cutter", "chill": "cooler"}},
}


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def proposal(service, proposal_id):
    result = service.command({"action": "proposal"})
    require(result["status"] == "PROPOSED", f"{proposal_id}: {result}")
    state = service.read()
    return next(p for p in state["proposals"] if p.proposal_id == result["proposal_id"])


def approve_all(service, current):
    for req in current.requirements:
        result = service.command({"action": "approve", "proposal_id": current.proposal_id,
                                  "participant": req.participant})
        require(result["status"] == "APPROVED", f"approval failed: {result}")


def import_scenario(name, event_id):
    service = PursuitService("LOCAL")
    result = service.command({"action": "import_event", "event_id": event_id,
                              "definition": SCENARIOS[name]})
    require(result["status"] == "CREATED", f"import failed: {result}")
    return service


def run_noop():
    service = import_scenario("no_op", "case-no-op")
    result = service.command({"action": "custom_disruption", "kind": "observed_start",
                              "activity": "beacon", "actual_start": 50})
    require(result["status"] == "RECORDED", str(result))
    current = proposal(service, "no-op")
    require(len(current.requirements) == EXPECTED["no_op"]["requirements"], "no-op asked for approval")
    activated = service.command({"action": "activate", "proposal_id": current.proposal_id})
    state = service.read()
    require(activated["status"] == EXPECTED["no_op"]["activation"], str(activated))
    require(state["accepted_plan"].version == EXPECTED["no_op"]["version"], "wrong no-op plan version")
    require(not state["blocked_commitments"], "safe no-op observation stayed blocked")


def run_partial():
    service = import_scenario("partial", "case-partial")
    service.command({"action": "custom_disruption", "kind": "observed_start",
                     "activity": "delivery", "actual_start": 3})
    first = proposal(service, "partial-first")
    require({r.participant for r in first.requirements} == {"courier", "line-operator", "inspector"},
            "unexpected initial approval participants")
    approve_all(service, first)
    service.command({"action": "custom_disruption", "kind": "activity_window",
                     "activity": "inspect", "start": 10, "end": 35})
    second = proposal(service, "partial-second")
    retained = set(service.read()["valid_approvals"][second.proposal_id])
    invalidated = {r.participant for r in second.requirements} - retained
    require(retained == EXPECTED["partial"]["retained"], f"unexpected retained approvals: {retained}")
    require(invalidated == EXPECTED["partial"]["invalidated"], f"unexpected invalidations: {invalidated}")
    for req in second.requirements:
        if req.participant not in retained:
            service.command({"action": "approve", "proposal_id": second.proposal_id,
                             "participant": req.participant})
    require(service.command({"action": "activate", "proposal_id": second.proposal_id})["status"] == "ACTIVATED",
            "valid partial replacement did not activate")


def run_shared():
    service = import_scenario("shared", "case-shared")
    service.command({"action": "custom_disruption", "kind": "observed_start",
                     "activity": "cut", "actual_start": 3})
    first = proposal(service, "shared-first")
    approve_all(service, first)
    service.command({"action": "custom_disruption", "kind": "resource_window",
                     "resource": "bench", "start": 0, "end": 35})
    second = proposal(service, "shared-second")
    retained = set(service.read()["valid_approvals"][second.proposal_id])
    invalidated = {r.participant for r in second.requirements} - retained
    require(retained == EXPECTED["shared"]["retained"], f"shared resource retained: {retained}")
    require(invalidated == EXPECTED["shared"]["invalidated"], f"shared invalidated: {invalidated}")
    old = service.command({"action": "activate", "proposal_id": first.proposal_id})
    require(old["status"] == "REJECTED", f"superseded proposal activated: {old}")
    for req in second.requirements:
        service.command({"action": "approve", "proposal_id": second.proposal_id,
                         "participant": req.participant})
    require(service.command({"action": "activate", "proposal_id": second.proposal_id})["status"] == "ACTIVATED",
            "reapproved shared-resource plan did not activate")


def run_unrelated_resource_retention():
    service = import_scenario("resource_isolation", "case-resource-isolation")
    for activity_name, start in (("cut", 2), ("chill", 12)):
        service.command({"action": "custom_disruption", "kind": "observed_start",
                         "activity": activity_name, "actual_start": start})
    first = proposal(service, "resource-first")
    require({r.participant for r in first.requirements} == {"cutter", "cooler"},
            "initial resource approvals missing")
    approve_all(service, first)
    service.command({"action": "custom_disruption", "kind": "resource_window",
                     "resource": "bench", "start": 0, "end": 15})
    second = proposal(service, "resource-second")
    retained = set(service.read()["valid_approvals"][second.proposal_id])
    invalidated = {r.participant for r in second.requirements} - retained
    require(retained == EXPECTED["resource_isolation"]["retained"],
            f"unrelated coldroom approval not retained: {retained}")
    require(invalidated == EXPECTED["resource_isolation"]["invalidated"],
            f"bench approval not invalidated: {invalidated}")


def run_protected_refusal():
    definition = {"name": "Cold chain", "activities": [
        activity("seal", 5, 10, (0, 30), state="IRREVERSIBLE")],
        "resource_windows": [], "participants": {"seal": "custodian"}}
    service = PursuitService("LOCAL")
    created = service.command({"action": "import_event", "event_id": "case-protected",
                              "definition": definition})
    require(created["status"] == "CREATED", str(created))
    service.command({"action": "custom_disruption", "kind": "observed_start",
                     "activity": "seal", "actual_start": 12})
    result = service.command({"action": "proposal"})
    state = service.read()
    require(result["status"] == EXPECTED["protected"]["search"], str(result))
    require(state["accepted_plan"].version == EXPECTED["protected"]["version"], "protected plan changed")
    require(state["blocked_commitments"] == ("seal",), "unsafe protected commitment was unblocked")


def run_initialization_edges():
    definition = SCENARIOS["no_op"]
    service = PursuitService("LOCAL")
    first = service.command({"action": "import_event", "event_id": "case-repeat", "definition": definition})
    second = service.command({"action": "import_event", "event_id": "case-repeat", "definition": definition})
    require(first["status"] == "CREATED" and second["status"] == "REJECTED", "repeat import changed event")
    state_before = service.read()
    duplicate = service.command({"action": "custom_disruption", "kind": "observed_start",
                                 "activity": "beacon", "actual_start": 50})
    assert duplicate["status"] == "RECORDED"
    state_after = service.read()
    require(state_after["revision"] == state_before["revision"] + 1, "disruption transition revision incorrect")
    bad = dict(definition)
    bad["activities"] = [activity("bad", 2, 0, (0, 2), deps=("absent",))]
    bad["participants"] = {"bad": "operator"}
    try:
        from pursuit_web import event_from_json
        event_from_json(bad)
        raise AssertionError("unknown dependency accepted")
    except ValueError as exc:
        require("unknown activity dependencies" in str(exc), f"unclear validation error: {exc}")
    malformed = json.loads(json.dumps(definition))
    malformed["activities"][0]["start"] = True
    try:
        from pursuit_web import event_from_json
        event_from_json(malformed)
        raise AssertionError("boolean accepted as integer start")
    except ValueError as exc:
        require("start must be an integer" in str(exc), f"unclear type error: {exc}")


def run_empty_concurrent_and_persistent_state():
    repository = InMemoryRepository()
    processor = CommandProcessor(repository)
    try:
        processor.read("empty-event")
        raise AssertionError("empty event did not raise EventNotFound")
    except EventNotFound:
        pass
    definition = SCENARIOS["no_op"]
    event, owners = __import__("pursuit_web").event_from_json(definition)
    barrier = Barrier(2)

    def initialize(pair):
        command_id, _ = pair
        barrier.wait()
        return processor.execute("concurrent-event", command_id,
            {"type": "create_event", "event": event, "participants": owners})

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(initialize, (("init-a", 1), ("init-b", 2))))
    require(sorted(x["status"] for x in outcomes) == ["CREATED", "REJECTED"],
            f"concurrent initialization was not serialized: {outcomes}")
    winner_id = "init-a" if outcomes[0]["status"] == "CREATED" else "init-b"
    restarted = CommandProcessor(repository)
    state = restarted.read("concurrent-event")
    require(state["revision"] == 1 and state["accepted_plan"].version == 1,
            "new processor did not recover the committed event")
    require(restarted.execute("concurrent-event", winner_id,
        {"type": "create_event", "event": event, "participants": owners})["status"] == "CREATED",
        "identical initialization replay changed its recorded outcome")


def run_lambda_read_states():
    import importlib
    import sys
    import types

    repository = InMemoryRepository()
    processor = CommandProcessor(repository)
    event, owners = __import__("pursuit_web").event_from_json(SCENARIOS["no_op"])
    processor.execute("lambda-seeded", "create", {"type": "create_event", "event": event, "participants": owners})
    revision, state = repository.read("lambda-seeded")

    class ReadOnlyTable:
        def get_item(self, TableName, Key, ConsistentRead):
            if Key["PK"]["S"] != "EVENT#lambda-seeded":
                return {}
            import json
            return {"Item": {"revision": {"N": str(revision)},
                              "state": {"S": json.dumps(state, separators=(",", ":"))}}}

    original_boto = sys.modules.get("boto3")
    original_lambda = sys.modules.get("pursuit_lambda")
    fake_boto = types.SimpleNamespace(client=lambda *_args, **_kwargs: ReadOnlyTable())
    original_table = __import__("os").environ.get("PURSUIT_TABLE")
    sys.modules["boto3"] = fake_boto
    __import__("os").environ["PURSUIT_TABLE"] = "unit-test-only"
    try:
        handler = importlib.import_module("pursuit_lambda").handler
        missing = handler({"event_id": "lambda-empty", "type": "read_event"}, None)
        require(missing == {"status": "NOT_FOUND", "event_id": "lambda-empty"},
                f"Lambda missing-event state was not structured: {missing}")
        initialized = decode(handler({"event_id": "lambda-seeded", "type": "read_event"}, None))
        require(initialized["event_id"] == "lambda-seeded" and initialized["accepted_plan"].version == 1,
                "Lambda initialized-event state could not be decoded")
    finally:
        if original_lambda is None:
            sys.modules.pop("pursuit_lambda", None)
        else:
            sys.modules["pursuit_lambda"] = original_lambda
        if original_boto is None:
            sys.modules.pop("boto3", None)
        else:
            sys.modules["boto3"] = original_boto
        if original_table is None:
            __import__("os").environ.pop("PURSUIT_TABLE", None)
        else:
            __import__("os").environ["PURSUIT_TABLE"] = original_table


def main():
    run_noop()
    run_partial()
    run_shared()
    run_unrelated_resource_retention()
    run_protected_refusal()
    run_initialization_edges()
    run_empty_concurrent_and_persistent_state()
    run_lambda_read_states()
    print({"unfamiliar_events": "PASS", "no_approval_noop": "PASS",
           "partial_invalidation": "PASS", "shared_resource_all_invalidated": "PASS",
           "protected_refusal": "PASS", "repeated_import_and_validation": "PASS",
           "empty_state_concurrency_persistence": "PASS",
           "lambda_empty_and_initialized_read_models": "PASS",
           "unrelated_resource_approval_retained": "PASS"})


if __name__ == "__main__":
    main()
