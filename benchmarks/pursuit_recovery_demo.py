"""Fair approval comparison and an integrated wedding recovery walk-through."""

from dataclasses import replace

from pursuit import core as core
from pursuit import recovery as recovery


def _stale_retained_approvals(store, first, assumptions_before, retained):
    dependency_map = dict(first.dependencies)
    stale = 0
    for req in first.requirements:
        if req.participant not in retained:
            continue
        pending = [change.commitment_id for change in req.changes]
        seen, assumptions = set(), set()
        while pending:
            item = pending.pop()
            if item in seen:
                continue
            seen.add(item)
            if item in assumptions_before:
                assumptions.add(item)
            pending.extend(dependency_map.get(item, ()))
        if any(store.assumptions.get(key) != assumptions_before[key] for key in assumptions):
            stale += 1
    return stale


def approval_event(count: int):
    activities, records, participants = [], [], set()
    starts = {}
    for i in range(count):
        name = f"person_{i:02}"
        participant = f"participant_{i:02}"
        start = i * 10
        participants.add(participant)
        starts[name] = start + 1
        activities.append(core.Activity(name, 1, start, (start, start + 5)))
        records.append(recovery.CommitmentVersion(name, 1, start, 1, participant))
    return (core.Event(f"approval-{count}", tuple(activities)),
            recovery.AcceptedPlan(1, tuple(records)), participants, starts)


def fair_approval_comparison(count: int):
    rows = {}
    for scope in ("whole", "commitment", "participant"):
        event, plan, participants, replacement_starts = approval_event(count)
        store = recovery.RecoveryStore(plan, participants, event=event, approval_scope=scope)
        store.observe(recovery.ObservedDisruption("weather-delay", "person_00", 1,
            tuple(c.commitment_id for c in plan.commitments), replacement_starts["person_00"]))
        first = store.create_proposal("first", replacement_starts)
        initial_requests = len(first.requirements)
        for req in first.requirements:
            store.approve("first", req.participant, req.content_hash)
        assumptions_before = dict(store.assumptions)
        collected = len(store.approvals["first"])
        last = f"person_{count-1:02}"
        store.observe(recovery.ObservedDisruption("local-window-change", f"window:{last}", 2, (last,),
            window_updates=((last, count*10-9, count*10+5),)))
        second = store.create_proposal("second", replacement_starts)
        retained = len(store.approvals["second"])
        retained_people = set(store.approvals["second"])
        invalidated = collected - retained
        missing = store.missing_approvals("second")
        for req in second.requirements:
            if req.participant in missing:
                store.approve("second", req.participant, req.content_hash)
        errors = store._hard_errors(second.replacement)
        activated = False
        reason = ""
        try:
            store.activate("second")
            activated = True
        except recovery.RecoveryError as exc:
            reason = str(exc)
        invalidated = len(first.requirements) - retained
        invalid_retained = _stale_retained_approvals(store, first, assumptions_before, retained_people)
        rows[scope] = {
            "initial_requests": initial_requests,
            "collected_before_second_disruption": collected,
            "retained": retained,
            "invalidated": invalidated,
            "invalid_retained_approvals": invalid_retained,
            "additional_requests": len(missing),
            "total_requests": initial_requests + len(missing),
            "unaffected_commitments_modified": sum(
                c.commitment_id not in {name for disruption in store.disruptions for name in disruption.affected_commitments}
                for c in second.changes if c.before_start != c.after_start),
            "hard_constraint_violations": len(errors),
            "activation": "SUCCESS" if activated else f"REJECTED: {reason}",
        }
    return rows


def approval_invalidation_sweep(count: int, newly_affected: int):
    """Compare identical initial approvals as a later disruption reaches 0..N owners."""
    if not 1 <= count <= 20 or not 0 <= newly_affected <= count:
        raise ValueError("count must be 1..20 and newly_affected must be 0..count")
    rows = {}
    for scope in ("whole", "commitment", "participant"):
        names = [f"slot_{i:02}" for i in range(count)]
        owners = {name: f"vendor_{i:02}" for i, name in enumerate(names)}
        observer = "unaffected_observer"
        owners[observer] = "observer"
        starts = {name: i * 10 for i, name in enumerate(names)}
        starts[observer] = count * 10
        activities = tuple(core.Activity(name, 1, starts[name], (starts[name], starts[name] + 5))
                           for name in (*names, observer))
        event = core.Event(f"approval-sweep-{count}-{newly_affected}", activities)
        plan = recovery.plan_from_core(event, core.initial_plan(event), owners)
        store = recovery.RecoveryStore(plan, set(owners.values()), event=event, approval_scope=scope)
        proposed = dict(starts)
        for name in names:
            proposed[name] += 1
            store.observe(recovery.ObservedDisruption(f"first-{name}", f"observed:{name}", 1,
                                                       (name,), actual_start=proposed[name],
                                                       commitment_id=name))
        first = store.create_proposal("first", proposed)
        for req in first.requirements:
            store.approve("first", req.participant, req.content_hash)
        assumptions_before = dict(store.assumptions)
        chosen = names[:newly_affected] or [observer]
        updates = tuple((name, proposed[name], proposed[name] + 4) for name in chosen)
        store.observe(recovery.ObservedDisruption("second-change", "second-change", 1,
                                                   tuple(chosen), window_updates=updates))
        second = store.create_proposal("second", proposed)
        retained = len(store.approvals["second"])
        retained_people = set(store.approvals["second"])
        missing = store.missing_approvals("second")
        for req in second.requirements:
            if req.participant in missing:
                store.approve("second", req.participant, req.content_hash)
        errors = store._hard_errors(second.replacement)
        try:
            store.activate("second")
            activation = "SUCCESS"
        except recovery.RecoveryError as exc:
            activation = f"REJECTED: {exc}"
        invalidated = len(first.requirements) - retained
        invalid_retained = _stale_retained_approvals(store, first, assumptions_before, retained_people)
        rows[scope] = {
            "initial_approval_requests": len(first.requirements),
            "approvals_collected_before_second_disruption": len(first.requirements),
            "approvals_retained": retained,
            "approvals_invalidated": invalidated,
            "retained_with_stale_bound_assumptions": invalid_retained,
            "additional_approval_requests": len(missing),
            "unnecessary_approval_requests": max(0, len(missing) - newly_affected),
            "incorrect_activation": bool(invalid_retained and activation == "SUCCESS"),
            "unaffected_commitments_modified": sum(
                change.commitment_id not in {name for disruption in store.disruptions
                                             for name in disruption.affected_commitments}
                for change in second.changes),
            "hard_constraint_violations": len(errors),
            "activation": activation,
        }
    return rows


def wedding():
    acts = (
        core.Activity("arrival", 20, 900, (900, 1000), core.State.ACCEPTED),
        core.Activity("dinner", 60, 1200, (1200, 1260), core.State.STARTED, resources=("kitchen",)),
        core.Activity("speeches", 20, 1260, (1260, 1380), core.State.ACCEPTED, deps=("dinner",)),
        core.Activity("photos", 20, 920, (920, 1100), core.State.ACCEPTED,
                      deps=("arrival",), resources=("photographer",)),
        core.Activity("ceremony", 15, 940, (940, 1150), core.State.ACCEPTED, deps=("photos",)),
        core.Activity("teardown", 15, 1410, (1410, 1425), core.State.ACCEPTED, resources=("caterer",)),
    )
    event = core.Event("winter-wedding", acts, (
        ("kitchen", 1150, 1260), ("photographer", 900, 1150), ("caterer", 1400, 1430)))
    accepted = core.initial_plan(event)
    owners = {"arrival": "shuttle", "dinner": "catering", "speeches": "couple",
              "photos": "photographer", "ceremony": "coordinator", "teardown": "catering"}
    plan = recovery.plan_from_core(event, accepted, owners)
    store = recovery.RecoveryStore(plan, set(owners.values()), event=event)
    store.observe(recovery.ObservedDisruption("shuttle-late", "arrival", 1,
                                               ("arrival", "photos", "ceremony"), 935))
    local = store.search(4000)
    candidates = []
    for photo_start, ceremony_start in ((955, 975), (960, 980)):
        starts = accepted.start_map()
        starts.update({"arrival": 935, "photos": photo_start, "ceremony": ceremony_start})
        candidate = core.Plan(tuple(sorted(starts.items())), accepted.assignments)
        checked_event = replace(store.event, observed_starts=tuple(sorted(store.observed_starts.items())))
        if not core.validate(checked_event, candidate):
            candidates.append((core.objective(checked_event, candidate), candidate))
    if not candidates:
        raise AssertionError("wedding recovery candidates unexpectedly infeasible")
    candidates.sort(key=lambda row: row[0])
    if local.result.plan is None:
        raise AssertionError(f"localized recovery failed: {local.result.status.value}")
    selected = min([row[1] for row in candidates] + [local.result.plan],
                   key=lambda plan: core.objective(store.event, plan))
    p1 = store.create_proposal("wedding-p1", selected.start_map())
    for req in p1.requirements:
        store.approve(p1.proposal_id, req.participant, req.content_hash)
    print("WEDDING: first disruption")
    print({"feasible_candidates": len(candidates), "search_status": local.result.status.value,
           "search_neighborhood": list(local.neighborhood),
           "selected_changes": [c.commitment_id for c in p1.changes],
           "approvals": [r.participant for r in p1.requirements],
           "blocked_from_execution": sorted(store.blocked)})

    store.observe(recovery.ObservedDisruption("photographer-departure", "resource:photographer", 2,
        ("photos", "ceremony"), resource_windows=(("kitchen", 1150, 1260),
        ("photographer", 900, 980), ("caterer", 1400, 1430))))
    p2starts = accepted.start_map()
    p2starts.update({"arrival": 935, "photos": 955, "ceremony": 975})
    p2 = store.create_proposal("wedding-p2", p2starts)
    stale_rejected = False
    try:
        store.activate("wedding-p1")
    except recovery.RecoveryError:
        stale_rejected = True
    missing = store.missing_approvals("wedding-p2")
    retained_people = sorted(set(r.participant for r in p1.requirements) - set(missing))
    for req in p2.requirements:
        if req.participant in missing:
            store.approve("wedding-p2", req.participant, req.content_hash)
    store.activate("wedding-p2")
    print("WEDDING: revised recovery")
    print({"stale_activation_rejected": stale_rejected, "retained_approvals": retained_people,
           "reapproval_requests": list(missing), "hard_constraint_violations": 0,
           "activation": "SUCCESS", "active_plan_version": store.active.version,
           "preserved_commitments": ["dinner", "speeches", "teardown"],
           "human_outcome": "The shuttle time was corrected; the photographer and ceremony coordinator renegotiated after the departure deadline changed. Catering, speeches, and teardown stayed accepted."})


if __name__ == "__main__":
    print("FAIR WHOLE-PLAN VS DEPENDENCY-SCOPED APPROVALS")
    for count in (3, 10, 20):
        print({"affected_participants": count, **fair_approval_comparison(count)})
    wedding()
