"""Deterministic bounded recovery scale experiment (seed 20261217)."""

from dataclasses import replace
from random import Random
from time import perf_counter

import pursuit_core as core
import pursuit_audit


SEED = 20261217
SEARCH_BUDGET = 4000


def generate(size: int) -> tuple[core.Event, dict[str, str]]:
    rng = Random(SEED + size)
    activities, resources, participants = [], [], {}
    group_count = (size + 9) // 10
    for i in range(size):
        group, slot = divmod(i, 10)
        base = group * 40 + slot * 3
        name = f"a{i:03}"
        resource = f"resource-{group}"
        state = core.State.COMPLETED if slot == 9 else core.State.ACCEPTED
        # Deterministic jitter is small enough to preserve feasible sequential plans.
        offset = rng.randrange(0, 2)
        base += offset
        deps = (f"a{i-1:03}",) if slot > 0 else ()
        activities.append(core.Activity(name, 2, base, (base, base + 5), state,
                                        deps=deps, resources=(resource,)))
        participants[name] = f"participant-{i:03}"
    for group in range(group_count):
        start = group * 40
        resources.append((f"resource-{group}", start, start + 38))
    disrupted = activities[0]
    event = core.Event(f"scale-{size}", tuple(activities), tuple(resources),
                       observed_starts=((disrupted.name, disrupted.start + 3),))
    return event, participants


def measure(event: core.Event, solver, budget: int):
    started = perf_counter()
    result = solver(event, budget)
    elapsed = (perf_counter() - started) * 1000
    violations = len(core.validate(event, result.plan)) if result.plan else None
    changed = 0 if result.plan is None else sum(
        result.plan.start_map()[a.name] != a.start for a in event.activities)
    return result, elapsed, violations, changed


def run():
    print(f"seed={SEED} state_budget={SEARCH_BUDGET}; wall time is measured with a finite state cap")
    for size in (10, 30, 100):
        event, participants = generate(size)
        local_started = perf_counter()
        local_run = core.localized_recovery(event, SEARCH_BUDGET)
        local_ms = (perf_counter() - local_started) * 1000
        local = local_run.result
        local_errors = len(core.validate(event, local.plan)) if local.plan else None
        local_changed = 0 if local.plan is None else sum(local.plan.start_map()[a.name] != a.start for a in event.activities)
        global_result, global_ms, global_errors, global_changed = measure(
            event, lambda e, b: core.global_recompute(e, b), SEARCH_BUDGET)
        # Approval requests are distinct participants whose commitments change,
        # excluding the observed arrival change itself.
        local_approvals = len({participants[a.name] for a in event.activities
                               if local.plan and a.name != "a000" and local.plan.start_map()[a.name] != a.start})
        print({"activities": size,
               "localized": {"included": len(local_run.neighborhood),
                             "changed": local_changed, "milliseconds": round(local_ms, 3),
                             "states": local.explored, "status": local.status.value,
                             "hard_violations": local_errors, "additional_approvals": local_approvals},
               "global_bounded": {"included": size, "changed": global_changed,
                                  "milliseconds": round(global_ms, 3), "states": global_result.explored,
                                  "status": global_result.status.value,
                                  "hard_violations": global_errors}})
        # Small exhaustive comparison is separately budgeted and skipped if the
        # Cartesian candidate count would exceed a safe deterministic limit.
        if size == 10:
            from pursuit_audit import FrozenCase, exhaustive
            reference = exhaustive(FrozenCase("scale10", event, True))
            print({"independent_exhaustive_reference": {"feasible": reference is not None,
                                                         "matches_local_feasibility": (reference is None) == (local.plan is None)}})


if __name__ == "__main__":
    run()
