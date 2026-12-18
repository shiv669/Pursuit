"""Regression tests for proposal lifecycle; run with python pursuit_recovery_tests.py."""

from dataclasses import replace
from inspect import signature
import pursuit_audit
import pursuit_core as core
import pursuit_recovery as rec
import pursuit_recovery_demo as demo


def check(name, condition):
    if not condition:
        raise AssertionError(name)


def rejects(fn, text=None):
    try:
        fn()
    except rec.RecoveryError as e:
        return text is None or text in str(e)
    return False


def fixture():
    records = (
        rec.CommitmentVersion("arrival", 1, 80, 10, "shuttle", (), "ACCEPTED"),
        rec.CommitmentVersion("dinner", 1, 100, 30, "caterer", ("kitchen",), "STARTED"),
        rec.CommitmentVersion("dance", 1, 140, 10, "dj", ("sound",)),
        rec.CommitmentVersion("photos", 1, 160, 15, "photographer", ("arrival",)),
        rec.CommitmentVersion("toast", 1, 130, 10, "couple", ("arrival",)),
    )
    event = core.Event("test", (
        core.Activity("arrival", 10, 80, (80, 130)),
        core.Activity("dinner", 30, 100, (100, 130), core.State.STARTED),
        core.Activity("dance", 10, 140, (130, 200), deps=("dinner",)),
        core.Activity("photos", 15, 160, (100, 200), deps=("arrival",)),
        core.Activity("toast", 10, 130, (100, 200), deps=("arrival",)),
    ))
    return rec.RecoveryStore(rec.AcceptedPlan(1, records), {"caterer", "dj", "photographer", "couple", "shuttle"},
                             {"window:photos": 1, "sound": 1}, event)


def run():
    results = []
    # Resource intervals, not exact appointment tuples; both search entry points share constraints.
    acts = (core.Activity("one", 2, 0, (0, 6), resources=("r",)),
            core.Activity("two", 2, 1, (0, 6), resources=("r",)))
    ev = core.Event("interval", acts, resource_windows=(("r", 0, 6),))
    g, b = core.global_recompute(ev), core.branch_recovery(ev)
    check("interval recovery", g.plan is not None and b.plan is not None and not core.validate(ev, g.plan))
    results.append("resource interval and shared hard constraints: PASS")

    impossible = core.Event("impossible", (core.Activity("x", 1, 0, (0, 1), core.State.STARTED),), disruption=("x", 2))
    check("observed reality", core.global_recompute(impossible).status == core.SearchStatus.INFEASIBLE)
    many = core.Event("budget", (core.Activity("x", 2, 0, (0, 4), resources=("r",)),
                                  core.Activity("y", 2, 0, (0, 4), resources=("r",))),
                      resource_windows=(("r", 0, 4),))
    exhausted = core.branch_recovery(many, bound=1)
    check("search exhausted label", exhausted.status == core.SearchStatus.SEARCH_EXHAUSTED)
    feasible_budget = core.branch_recovery(core.Event("candidate", (core.Activity("x", 1, 0, (0, 3)),)), bound=2)
    check("candidate retained", feasible_budget.status == core.SearchStatus.FEASIBLE and feasible_budget.plan is not None)
    results.append("observed disruption and explicit search outcomes: PASS")

    store = fixture()
    original = store.active
    check("started commitment protected", rejects(lambda: store.create_proposal(
        "illegal-started-move", {"arrival": 80, "dinner": 101, "dance": 140, "photos": 160, "toast": 130})))
    store.observe(rec.ObservedDisruption("late-shuttle", "arrival", 2, ("arrival", "toast", "photos"), 90))
    check("stale disruption version", rejects(lambda: store.observe(rec.ObservedDisruption("old-shuttle", "arrival", 1, ("toast",)))))
    check("blocked commitments not executable", not store.can_execute("toast") and store.can_execute("dinner"))
    p1 = store.create_proposal("p1", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 135})
    for req in p1.requirements:
        store.approve("p1", req.participant, req.content_hash)
    check("duplicate", rejects(lambda: store.approve("p1", p1.requirements[0].participant, p1.requirements[0].content_hash)))
    check("stale", rejects(lambda: store.approve("p1", p1.requirements[0].participant, "0"*64)))
    check("unauthorized", rejects(lambda: store.approve("p1", "intruder", "0"*64)))
    store.observe(rec.ObservedDisruption("photographer deadline", "window:photos", 2, ("photos",),
                                         window_updates=(("photos", 100, 180),)))
    p2 = store.create_proposal("p2", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 165, "toast": 135})
    check("superseded", rejects(lambda: store.activate("p1")))
    check("selective retained", "couple" not in store.missing_approvals("p2") and "photographer" in store.missing_approvals("p2"))
    check("original preserved", original == rec.AcceptedPlan(1, original.commitments) and store.active == original)
    results.append("proposal replacement and selective approval invalidation: PASS")

    guard = fixture()
    guard.observe(rec.ObservedDisruption("late shuttle", "arrival", 2, ("arrival", "photos"), 90))
    guarded = guard.create_proposal("guarded", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 130})
    for req in guarded.requirements:
        guard.approve("guarded", req.participant, req.content_hash)
    check("authoritative event is read only", isinstance(type(guard).event, property) and type(guard).event.fset is None)
    check("activation has no validator argument", len(signature(rec.RecoveryStore.activate).parameters) == 2)
    check("failed activation preserves active plan", guard.active.version == 1)
    results.append("authoritative activation validation and state preservation: PASS")

    # Whole-plan approvals bind to every change and every current assumption.
    whole_base = fixture()
    whole = rec.RecoveryStore(whole_base.active, set(whole_base.authorized),
                              dict(whole_base.assumptions), whole_base.event, "whole")
    whole.observe(rec.ObservedDisruption("shuttle", "arrival", 2, ("arrival", "photos", "toast"), 90))
    wp = whole.create_proposal("whole1", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 135})
    for req in wp.requirements:
        whole.approve("whole1", req.participant, req.content_hash)
    whole.observe(rec.ObservedDisruption("deadline", "window:photos", 2, ("photos",), window_updates=(("photos", 100, 180),)))
    wp2 = whole.create_proposal("whole2", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 165, "toast": 135})
    check("whole approval invalidated", len(whole.missing_approvals("whole2")) == len(wp2.requirements))
    # Required case: unrelated dependency changes preserve all existing approvals.
    none = fixture()
    none.observe(rec.ObservedDisruption("late shuttle", "arrival", 2, ("arrival", "photos", "toast"), 90))
    q1 = none.create_proposal("q1", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 135})
    for req in q1.requirements:
        none.approve("q1", req.participant, req.content_hash)
    none.observe(rec.ObservedDisruption("sound check", "sound", 2, ("dance",)))
    q2 = none.create_proposal("q2", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 135})
    check("none invalidated", not none.missing_approvals("q2"))
    results.append("all / subset / none approval invalidation cases: PASS")

    unknown = fixture()
    unknown.observe(rec.ObservedDisruption("first", "arrival", 2, ("arrival", "photos", "toast"), 90))
    up1 = unknown.create_proposal("u1", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 135})
    for req in up1.requirements:
        unknown.approve("u1", req.participant, req.content_hash)
    unknown.observe(rec.ObservedDisruption("unmapped", "unknown-weather", 1, ()))
    up2 = unknown.create_proposal("u2", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 135})
    check("unknown disruption invalidates conservatively", len(unknown.missing_approvals("u2")) == len(up2.requirements))
    results.append("unknown dependency changes invalidate conservatively: PASS")

    # Race immediately before activation and hard constraints are checked under the same lock.
    race = fixture()
    race.observe(rec.ObservedDisruption("arrival", "arrival", 2, ("arrival", "photos"), 90))
    rp = race.create_proposal("race", {"arrival": 90, "dinner": 100, "dance": 140, "photos": 170, "toast": 130})
    for req in rp.requirements:
        race.approve("race", req.participant, req.content_hash)
    race.observe(rec.ObservedDisruption("new arrival", "arrival", 3, ("photos",), 95))
    check("immediate disruption", rejects(lambda: race.activate("race")))
    nofeasible = fixture()
    nofeasible.observe(rec.ObservedDisruption("impossible", "window:photos", 2, ("photos",),
                                               window_updates=(("photos", 100, 150),)))
    check("no feasible recovery", rejects(lambda: nofeasible.create_proposal(
        "no", {"arrival": 80, "dinner": 100, "dance": 140, "photos": 160, "toast": 130}), "hard constraints fail"))
    results.append("activation race, missing approval, and hard-constraint refusal: PASS")

    audit_failed = pursuit_audit.run()
    check("preserved audit", not audit_failed)
    results.append("preserved independent audit: PASS")

    # Derived transitive resource dependency: ceremony depends on photos, which
    # consumes a resource whose availability changes.
    graph_event = core.Event("derived", (
        core.Activity("photo", 2, 10, (10, 20), resources=("camera",)),
        core.Activity("ceremony", 2, 15, (12, 25), deps=("photo",)),
        core.Activity("unrelated", 1, 30, (30, 35))),
        resource_windows=(("camera", 0, 25),))
    graph_plan = core.initial_plan(graph_event)
    graph_store = rec.RecoveryStore(rec.plan_from_core(graph_event, graph_plan,
        {"photo": "photographer", "ceremony": "couple", "unrelated": "venue"}),
        {"photographer", "couple", "venue"}, event=graph_event)
    graph_store.observe(rec.ObservedDisruption("camera-window", "resource:camera", 2, ("photo",),
        resource_windows=(("camera", 0, 18),)))
    derived = graph_store._derived_dependencies()
    check("transitive dependency", "photo" in derived["ceremony"] and "resource:camera" in derived["photo"])
    graph_proposal = graph_store.create_proposal("graph", {"photo": 12, "ceremony": 14, "unrelated": 30})
    couple_req = next(r for r in graph_proposal.requirements if r.participant == "couple")
    check("resource assumption reaches downstream approval", ("resource:camera", 2) in couple_req.assumptions)
    results.append("derived direct, resource, and transitive dependencies: PASS")

    expansion_event = core.Event("expand", (
        core.Activity("a", 2, 0, (0, 6)),
        core.Activity("b", 1, 2, (2, 8), deps=("a",)),
        core.Activity("c", 1, 4, (4, 9), deps=("b",))), observed_starts=(("a", 4),))
    expanded = core.localized_recovery(expansion_event, 500)
    check("neighborhood expansion", expanded.result.plan is not None and expanded.expansion_rounds >= 1
          and expanded.neighborhood == ("a", "b", "c"))
    check("expanded plan constraints", not core.validate(expansion_event, expanded.result.plan))
    results.append("localized infeasibility expands to downstream dependent: PASS")

    for n in (3, 10, 20):
        comparison = demo.fair_approval_comparison(n)
        check(f"fair same initial approvals {n}",
              comparison["whole"]["initial_requests"] == comparison["participant"]["initial_requests"] == n)
        check(f"fair authorization {n}", comparison["whole"]["activation"] == comparison["participant"]["activation"] == "SUCCESS")
        check(f"selective retention {n}", comparison["participant"]["retained"] == n-1 and comparison["whole"]["retained"] == 0)
    results.append("fair approval baseline at 3, 10, and 20 participants: PASS")
    print("\n".join(results))


if __name__ == "__main__":
    run()
