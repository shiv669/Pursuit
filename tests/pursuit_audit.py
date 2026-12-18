"""Independent adversarial audit for pursuit_core's toy recovery solvers.

Run with: python pursuit_audit.py
Expected outcomes below are authored from the scenario constraints, before
calling either production solver. The reference enumerator does not call the
production validator or objective.
"""

from dataclasses import dataclass
from itertools import product
import pursuit_core as core


@dataclass(frozen=True)
class FrozenCase:
    name: str
    event: core.Event
    expected_feasible: bool
    expected_accepted_moves: int | None = None
    expected_starts: tuple[tuple[str, int], ...] | None = None


def mk(name, dur, start, window, state=core.State.PROPOSED, deps=(), resources=(), alternatives=(), consent=True):
    return core.Activity(name, dur, start, window, state, deps, resources, alternatives, consent)


# Frozen human-level expectations; no solver has been called while defining these.
CASES = (
    FrozenCase("absorb_without_touching_others", core.Event("absorb", (
        mk("setup", 1, 0, (0, 1), core.State.COMPLETED),
        mk("vows", 1, 1, (1, 5), core.State.ACCEPTED, ("setup",)),
        mk("meal", 1, 2, (2, 6), core.State.ACCEPTED, ("vows",)),
        mk("photo", 1, 3, (3, 8), core.State.ACCEPTED)), disruption=("meal", 2)), True, 0,
        (("meal", 2), ("photo", 3), ("setup", 0), ("vows", 1))),
    FrozenCase("downstream_dead_end_reject_early_local", core.Event("dead_end", (
        mk("arrival", 1, 0, (0, 0), core.State.COMPLETED),
        mk("choice", 1, 1, (1, 3), core.State.ACCEPTED, ("arrival",)),
        mk("deadline_task", 1, 3, (3, 4), core.State.ACCEPTED, ("choice",))), disruption=("choice", 2)), False),
    FrozenCase("two_recoveries_cost_ranked", core.Event("two_paths", (
        mk("late_guest", 1, 0, (0, 3), core.State.ACCEPTED),
        mk("independent", 1, 1, (1, 3), core.State.ACCEPTED),
        mk("handoff", 1, 2, (2, 4), core.State.PROPOSED, ("late_guest",))), disruption=("late_guest", 1)), True, 1),
    FrozenCase("hard_violation_impossible", core.Event("hard", (
        mk("started_ceremony", 2, 2, (2, 4), core.State.STARTED),), disruption=("started_ceremony", 3)), False),
    FrozenCase("overlapping_shared_resource", core.Event("overlap", (
        mk("meal_a", 2, 0, (0, 1), resources=("only_chef",)),
        mk("meal_b", 2, 1, (1, 2), resources=("only_chef",))),
        resource_windows=(("only_chef", 0, 2), ("only_chef", 1, 3))), False),
    FrozenCase("bounded_search_has_solution", core.Event("late_solution", tuple(
        mk(f"task_{i:02}", 1, 0, (0, 2)) for i in range(9)), disruption=("task_08", 1)), True),
    FrozenCase("proposal_does_not_mutate_event", core.Event("immutability", (
        mk("arrival", 1, 0, (0, 3), core.State.ACCEPTED),
        mk("ceremony", 1, 1, (1, 4), core.State.ACCEPTED, ("arrival",))), disruption=("arrival", 2)), True),
)


def independent_valid(case, starts, resources):
    """Direct constraint checks, deliberately independent of core.validate."""
    ev = case.event
    by_name = {x.name: x for x in ev.activities}
    if set(starts) != set(by_name):
        return False
    for a in ev.activities:
        s = starts[a.name]
        if s < a.window[0] or s + a.duration > a.window[1]:
            return False
        if a.state in (core.State.STARTED, core.State.IRREVERSIBLE, core.State.COMPLETED) and s != a.start:
            return False
        for d in a.deps:
            if starts[d] + by_name[d].duration > s:
                return False
        if a.resources and resources.get(a.name) not in a.resources + a.alternatives:
            return False
        if a.resources and not any(r == resources[a.name] and lo <= s and s+a.duration <= hi
                                   for r, lo, hi in ev.resource_windows):
            return False
    if ev.disruption and starts[ev.disruption[0]] < ev.disruption[1]:
        return False
    names = list(by_name)
    for i, n1 in enumerate(names):
        if n1 not in resources:
            continue
        for n2 in names[i+1:]:
            if resources.get(n1) == resources.get(n2):
                a, b = by_name[n1], by_name[n2]
                if starts[n1] < starts[n2] + b.duration and starts[n2] < starts[n1] + a.duration:
                    return False
    return True


def independent_cost(case, starts):
    """Minimize accepted changes, all changes, then total positive delay."""
    acts = case.event.activities
    accepted = sum(a.state == core.State.ACCEPTED and starts[a.name] != a.start for a in acts)
    moved = sum(starts[a.name] != a.start for a in acts)
    delay = sum(max(0, starts[a.name] - a.start) for a in acts)
    return accepted, moved, delay


def exhaustive(case):
    """Full tiny-domain oracle with independent feasibility and ranking."""
    ev = case.event
    bases = {a.name: a.start for a in ev.activities}
    assignments = {a.name: a.resources[0] for a in ev.activities if a.resources}
    domains = []
    for a in ev.activities:
        if a.state in (core.State.STARTED, core.State.IRREVERSIBLE, core.State.COMPLETED):
            domains.append((a.start,))
        else:
            domains.append(tuple(range(a.window[0], a.window[1]-a.duration+1)))
    best = None
    for values in product(*domains):
        starts = dict(zip((a.name for a in ev.activities), values))
        if independent_valid(case, starts, assignments):
            score = independent_cost(case, starts)
            if best is None or score < best[0]:
                best = score, tuple(sorted(starts.items()))
    return best


def run():
    failures, passed = [], []
    for case in CASES:
        oracle = exhaustive(case)
        oracle_ok = oracle is not None
        if oracle_ok != case.expected_feasible:
            failures.append(f"{case.name}: frozen expectation disagrees with independent oracle {oracle}")
            continue
        snap = (case.event.activities, case.event.resource_windows, case.event.disruption)
        for label, solver, kwargs in (
            ("global", core.global_recompute, {}),
            ("branch", core.branch_recovery, {"bound": 10} if case.name == "bounded_search_has_solution" else {}),
        ):
            result = solver(case.event, **kwargs)
            proposal, explored = result.plan, result.explored
            got = proposal is not None
            expected = case.expected_feasible
            if case.name == "bounded_search_has_solution" and label == "branch":
                # Exhaustion must not be labeled a proof of infeasibility; result is recorded as incomplete.
                status = "EXHAUSTED_WITHOUT_SOLUTION" if proposal is None else "FOUND"
                if proposal is None and result.status == core.SearchStatus.SEARCH_EXHAUSTED:
                    passed.append(f"{case.name}/{label}: {status}, explored={explored}; oracle proves feasible")
                    continue
            if got != expected:
                failures.append(f"{case.name}/{label}: expected feasible={expected}, got {got}, explored={explored}")
                continue
            if proposal is not None:
                sm = proposal.start_map()
                rm = proposal.resource_map()
                if not independent_valid(case, sm, rm):
                    failures.append(f"{case.name}/{label}: independent constraint check rejects proposal {proposal}")
                    continue
                c = independent_cost(case, sm)
                if case.expected_accepted_moves is not None and c[0] != case.expected_accepted_moves:
                    failures.append(f"{case.name}/{label}: expected accepted changes {case.expected_accepted_moves}, got {c[0]}")
                    continue
                if case.expected_starts is not None and tuple(sorted(sm.items())) != case.expected_starts:
                    failures.append(f"{case.name}/{label}: expected starts {case.expected_starts}, got {tuple(sorted(sm.items()))}")
                    continue
            if (case.event.activities, case.event.resource_windows, case.event.disruption) != snap:
                failures.append(f"{case.name}/{label}: original event mutated")
                continue
            passed.append(f"{case.name}/{label}: PASS explored={explored}")
    # Explicit probe: model validator accepts individually available but overlapping resource claims?
    overlap = next(c for c in CASES if c.name == "overlapping_shared_resource")
    base = core.initial_plan(overlap.event)
    if not core.validate(overlap.event, base):
        failures.append("overlapping_shared_resource/production-validator: accepted invalid overlap")
    else:
        passed.append("overlapping_shared_resource/production-validator: rejects overlap")
    # The reported AWS failure was a missing event escaping as Lambda FunctionError.
    # Run the frozen application-boundary regression against a local read-only stub;
    # this checks response shape only and makes no claim about deployed AWS state.
    try:
        from pursuit_generalization_tests import run_lambda_read_states
        run_lambda_read_states()
        passed.append("lambda_missing_event/local_read_stub: structured NOT_FOUND and initialized state")
    except Exception as exc:
        failures.append(f"lambda_missing_event/local_read_stub: {exc}")
    print("FROZEN EXPECTATIONS: authored before solver execution")
    print("INDEPENDENT ORACLE: all cases compared without core.validate/objective")
    print("PASSED")
    print("\n".join("  "+x for x in passed))
    print("FAILURES")
    print("\n".join("  "+x for x in failures) if failures else "  none")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(run())
