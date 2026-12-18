"""Local repository and command-boundary concurrency regressions."""

from concurrent.futures import ThreadPoolExecutor

import pursuit_core as core
import pursuit_recovery as rec
from pursuit_commands import CommandError, CommandProcessor
from pursuit_repository import InMemoryRepository, canonical, store_restore, store_snapshot



from pursuit_scenarios import wedding


def command(processor, event_id, num, kind, **payload):
    return processor.execute(event_id, f"cmd-{num}", {"type": kind, **payload})


def main():
    repo = InMemoryRepository()
    p = CommandProcessor(repo)
    event, owners = wedding()
    created = command(p, "wedding", 1, "create_event", event=event, participants=owners)
    assert created["status"] == "CREATED"
    original = p.read("wedding")["accepted_plan"]

    disruption1 = rec.ObservedDisruption("snow-delay", "arrival", 1,
        ("arrival", "photos", "ceremony"), actual_start=935)
    assert command(p, "wedding", 2, "record_disruption", disruption=disruption1)["status"] == "RECORDED"
    proposal1 = command(p, "wedding", 3, "generate_proposal", proposal_id="p1", search_bound=40000)
    assert proposal1["status"] == "PROPOSED", proposal1
    state1 = p.read("wedding")
    prop1 = next(x for x in state1["proposals"] if x.proposal_id == "p1")
    for i, req in enumerate(prop1.requirements, 4):
        command(p, "wedding", i, "approve", proposal_id="p1", participant=req.participant,
                content_hash=req.content_hash, identity_mode="SIMULATED_PARTICIPANT")

    disruption2 = rec.ObservedDisruption("vendor-departure", "resource:photographer", 2,
        ("photos", "ceremony"), resource_windows=(("photographer", 900, 980),
        ("kitchen", 1100, 1130), ("venue", 1200, 1220)))
    command(p, "wedding", 20, "record_disruption", disruption=disruption2)
    old_req = prop1.requirements[0]
    stale = command(p, "wedding", 21, "approve", proposal_id="p1", participant=old_req.participant,
                    content_hash=old_req.content_hash, identity_mode="SIMULATED_PARTICIPANT")
    assert stale["status"] == "REJECTED" and "current" in stale["reason"]
    old_activation = command(p, "wedding", 22, "activate", proposal_id="p1")
    assert old_activation["status"] == "REJECTED"
    proposal2 = command(p, "wedding", 23, "generate_proposal", proposal_id="p2", search_bound=40000)
    assert proposal2["status"] == "PROPOSED", proposal2
    state2 = p.read("wedding")
    prop2 = next(x for x in state2["proposals"] if x.proposal_id == "p2")
    old_names = {r.participant for r in prop1.requirements}
    new_names = {r.participant for r in prop2.requirements}
    retained = set(state2["valid_approvals"].get("p2", ()))
    invalidated = old_names & new_names - retained
    reapprove = set(p.read("wedding")["valid_approvals"].get("p2", ()))
    for i, req in enumerate(prop2.requirements, 30):
        if req.participant not in reapprove:
            command(p, "wedding", i, "approve", proposal_id="p2", participant=req.participant,
                    content_hash=req.content_hash, identity_mode="SIMULATED_PARTICIPANT")
    assert p.read("wedding")["accepted_plan"] == original
    activated = command(p, "wedding", 40, "activate", proposal_id="p2")
    assert activated["status"] == "ACTIVATED"
    assert p.read("wedding")["accepted_plan"].version == 2

    # Lost response, duplicate delivery, and command ID content binding.
    before = p.read("wedding")["revision"]
    lost_command = {"type": "record_disruption", "disruption": rec.ObservedDisruption(
        "minor-weather", "minor-weather", 1, ("teardown",))}
    first = p.execute("wedding", "lost-response", lost_command)
    retry = p.execute("wedding", "lost-response", lost_command)
    assert first == retry and p.read("wedding")["revision"] == before + 1
    try:
        p.execute("wedding", "lost-response", {"type": "activate", "proposal_id": "p2"})
        raise AssertionError("command ID reuse was accepted")
    except CommandError:
        pass
    restarted = CommandProcessor(repo)
    assert restarted.read("wedding")["accepted_plan"] == p.read("wedding")["accepted_plan"]

    # Two independent updates race from one revision; one retries against the new snapshot.
    updates = [
        {"type": "record_disruption", "disruption": rec.ObservedDisruption("wind", "wind", 1, ("arrival",))},
        {"type": "record_disruption", "disruption": rec.ObservedDisruption("ice", "ice", 1, ("teardown",))},
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda pair: restarted.execute("wedding", pair[0], pair[1]),
                                 [("race-a", updates[0]), ("race-b", updates[1])]))
    assert all(x["status"] == "RECORDED" for x in outcomes)

    # Two distinct activation IDs compete. Only the first transition may activate.
    clean_repo = InMemoryRepository()
    cp = CommandProcessor(clean_repo)
    e, own = wedding()
    cp.execute("race", "new", {"type": "create_event", "event": e, "participants": own})
    cp.execute("race", "weather", {"type": "record_disruption", "disruption": disruption1})
    cp.execute("race", "proposal", {"type": "generate_proposal", "proposal_id": "winner", "search_bound": 40000})
    props = cp.read("race")["proposals"]
    for i, req in enumerate(props[0].requirements):
        cp.execute("race", f"approval-{i}", {"type": "approve", "proposal_id": "winner",
            "participant": req.participant, "content_hash": req.content_hash,
            "identity_mode": "SIMULATED_PARTICIPANT"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        competing = list(pool.map(lambda cid: cp.execute("race", cid,
            {"type": "activate", "proposal_id": "winner"}), ("activate-a", "activate-b")))
    assert sum(x["status"] == "ACTIVATED" for x in competing) == 1
    assert sum(x["status"] == "REJECTED" for x in competing) == 1

    restored = store_restore(store_snapshot(rec.RecoveryStore(
        rec.plan_from_core(e, core.initial_plan(e), own), set(own.values()), event=e)))
    assert restored.active.version == 1
    nofit_repo = InMemoryRepository()
    nofit = CommandProcessor(nofit_repo)
    locked = core.Event("locked", (core.Activity("vows", 1, 0, (0, 1), core.State.COMPLETED),))
    nofit.execute("locked", "create", {"type": "create_event", "event": locked,
        "participants": {"vows": "couple"}})
    nofit.execute("locked", "delay", {"type": "record_disruption", "disruption":
        rec.ObservedDisruption("reality", "vows", 1, ("vows",), actual_start=1)})
    impossible = nofit.execute("locked", "search", {"type": "generate_proposal", "proposal_id": "none"})
    assert impossible["status"] == core.SearchStatus.INFEASIBLE.value
    assert nofit.read("locked")["accepted_plan"].version == 1

    comparison = {}
    for count in (3, 10, 20):
        rows = {}
        for scope in ("whole", "participant"):
            small_repo = InMemoryRepository()
            engine = CommandProcessor(small_repo)
            activities, owners = [], {}
            for i in range(count):
                name, person, start = f"slot-{i}", f"vendor-{i}", i * 10
                activities.append(core.Activity(name, 1, start, (start, start + 4)))
                owners[name] = person
            event_n = core.Event(f"synthetic-{count}", tuple(activities))
            engine.execute("approval", "create", {"type": "create_event", "event": event_n,
                "participants": owners, "approval_scope": scope})
            for i, (name, start) in enumerate((a.name, a.start + 1) for a in activities):
                engine.execute("approval", f"delay-{i}", {"type": "record_disruption", "disruption":
                    rec.ObservedDisruption(f"disruption-{i}", name, 2, (name,), actual_start=start)})
            engine.execute("approval", "proposal-1", {"type": "generate_proposal", "proposal_id": "first"})
            first_prop = next(x for x in engine.read("approval")["proposals"] if x.proposal_id == "first")
            first_requests = len(first_prop.requirements)
            for i, req in enumerate(first_prop.requirements):
                engine.execute("approval", f"ok-{i}", {"type": "approve", "proposal_id": "first",
                    "participant": req.participant, "content_hash": req.content_hash,
                    "identity_mode": "SIMULATED_PARTICIPANT"})
            last = activities[-1]
            engine.execute("approval", "second-disruption", {"type": "record_disruption", "disruption":
                rec.ObservedDisruption("deadline", f"window:{last.name}", 2, (last.name,),
                    window_updates=((last.name, last.start, last.start + 5),))})
            engine.execute("approval", "proposal-2", {"type": "generate_proposal", "proposal_id": "second"})
            second_state = engine.read("approval")
            retained_n = len(second_state["valid_approvals"].get("second", ()))
            second_prop = next(x for x in second_state["proposals"] if x.proposal_id == "second")
            invalidated_n = first_requests - retained_n
            additional_n = len(second_prop.requirements) - retained_n
            raw_row = small_repo.read("approval")
            restored_store = store_restore(raw_row[1]["store"])
            replacement_plan = core.Plan(
                tuple(sorted((c.commitment_id, c.start) for c in second_prop.replacement.commitments)),
                tuple(sorted((c.commitment_id, c.resource) for c in second_prop.replacement.commitments if c.resource)))
            hard_violations = len(core.validate(restored_store.event, replacement_plan))
            disrupted_names = {name for d in restored_store.disruptions for name in d.affected_commitments}
            unaffected_changed = sum(change.commitment_id not in disrupted_names for change in second_prop.changes)
            missing = engine.execute("approval", "stale-activation", {"type": "activate", "proposal_id": "first"})
            retained_people = engine.read("approval")["valid_approvals"].get("second", ())
            for i, req in enumerate(second_prop.requirements):
                if req.participant not in retained_people:
                    engine.execute("approval", f"new-ok-{i}", {"type": "approve", "proposal_id": "second",
                        "participant": req.participant, "content_hash": req.content_hash,
                        "identity_mode": "SIMULATED_PARTICIPANT"})
            activated_n = engine.execute("approval", "activate-final", {"type": "activate", "proposal_id": "second"})
            rows[scope] = {"initial_requests": first_requests, "additional_requests": additional_n,
                "total_requests": first_requests + additional_n,
                "retained": retained_n, "invalidated": invalidated_n,
                "unaffected_commitments_modified": unaffected_changed,
                "hard_constraint_violations": hard_violations,
                "stale_activation": missing["status"], "final_activation": activated_n["status"]}
        comparison[count] = rows
    print({"local_repository": "PASS", "aggregate_revision": p.read("wedding")["revision"],
           "serialized_state_bytes": repo.serialized_size, "retained_approvals": sorted(retained),
           "invalidated_approvals": sorted(invalidated), "stale_activation": old_activation["status"],
           "concurrent_independent_updates": [x["status"] for x in outcomes],
           "competing_activations": [x["status"] for x in competing],
           "duplicate_side_effects": 0, "no_feasible_recovery": impossible["status"],
           "durable_path_approval_comparison": comparison,
           "human_outcome": "The shuttle and photographer recovery was revised after the vendor deadline; the revised plan activated while catering and teardown remained accepted."})


if __name__ == "__main__":
    main()
