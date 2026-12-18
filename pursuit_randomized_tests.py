"""Seeded tiny-instance differential check; unknown search is never infeasible."""

from itertools import product
import random

import pursuit_core as core


SEED = 20261218
CASES = 28


def exhaustive(event):
    by_name = {a.name: a for a in event.activities}
    fixed = dict(event.observed_starts)
    if event.disruption:
        fixed.setdefault(*event.disruption)
    domains = []
    for a in event.activities:
        if a.name in fixed:
            domains.append((fixed[a.name],))
        elif a.state in (core.State.STARTED, core.State.IRREVERSIBLE, core.State.COMPLETED) or a.change_prohibited:
            domains.append((a.start,))
        else:
            domains.append(tuple(range(a.window[0], a.window[1] - a.duration + 1)))
    for values in product(*domains):
        starts = dict(zip(by_name, values))
        good = True
        for a in event.activities:
            if starts[a.name] < a.window[0] or starts[a.name] + a.duration > a.window[1]:
                good = False
            if any(starts[d] + by_name[d].duration > starts[a.name] for d in a.deps):
                good = False
            if a.change_prohibited and starts[a.name] != a.start:
                good = False
            if a.state in (core.State.IRREVERSIBLE, core.State.COMPLETED) and starts[a.name] != a.start:
                good = False
            if a.state == core.State.STARTED and a.name not in fixed and starts[a.name] != a.start:
                good = False
            if a.name in fixed and starts[a.name] != fixed[a.name]:
                good = False
        if good:
            return starts
    return None


def independently_valid(event, plan):
    starts = plan.start_map()
    by_name = {a.name: a for a in event.activities}
    fixed = dict(event.observed_starts)
    if event.disruption:
        fixed.setdefault(*event.disruption)
    if set(starts) != set(by_name):
        return False
    for a in event.activities:
        t = starts[a.name]
        if t < a.window[0] or t + a.duration > a.window[1]:
            return False
        if a.name in fixed and t != fixed[a.name]:
            return False
        if a.change_prohibited and t != a.start:
            return False
        if a.state in (core.State.IRREVERSIBLE, core.State.COMPLETED) and t != a.start:
            return False
        if a.state == core.State.STARTED and a.name not in fixed and t != a.start:
            return False
        if any(starts[d] + by_name[d].duration > t for d in a.deps):
            return False
    return True


def generated(rng, index):
    count = rng.randint(2, 5)
    acts = []
    for i in range(count):
        duration = rng.randint(1, 2)
        lo, hi = 0, 7
        prior = tuple(f"a{j}" for j in range(i) if rng.random() < 0.22
                      and acts[j].start + acts[j].duration <= 7 - duration)
        state = core.State.COMPLETED if rng.random() < 0.08 else core.State.PROPOSED
        floor = max((next(a.start + a.duration for a in acts if a.name == dep) for dep in prior), default=lo)
        start = rng.randint(floor, hi - duration)
        acts.append(core.Activity(f"a{i}", duration, start, (lo, hi), state, prior))
    movable = [i for i, activity in enumerate(acts) if activity.state != core.State.COMPLETED]
    focus = rng.choice(movable)
    fixed = rng.randint(0, 7 - acts[focus].duration)
    return core.Event(f"random-{index}", tuple(acts), observed_starts=((f"a{focus}", fixed),))


def run():
    rng = random.Random(SEED)
    inconclusive = []
    # Preserved counterexample from the first generated run: the impacted
    # component was disconnected from an invalid accepted boundary, and local
    # INFEASIBLE used to be returned without expanding the remaining activities.
    preserved = core.Event("disconnected-invalid-boundary", (
        core.Activity("a0", 1, 6, (0, 7)),
        core.Activity("a1", 2, 2, (0, 7), deps=("a0",)),
        core.Activity("a2", 1, 5, (0, 7))), observed_starts=(("a2", 6),))
    witness = exhaustive(preserved)
    recovered = core.localized_recovery(preserved, bound=50000).result
    assert witness is not None and recovered.plan is not None
    assert independently_valid(preserved, recovered.plan)
    for index in range(CASES):
        event = generated(rng, index)
        oracle = exhaustive(event)
        result = core.localized_recovery(event, bound=50000).result
        if result.plan is not None:
            assert independently_valid(event, result.plan), f"case {index}: invalid returned candidate"
            assert oracle is not None, f"case {index}: solver found candidate; oracle found none"
        elif result.status == core.SearchStatus.INFEASIBLE:
            assert oracle is None, f"case {index}: false infeasibility proof; event={event!r}; witness={oracle!r}"
        elif result.status == core.SearchStatus.SEARCH_EXHAUSTED:
            inconclusive.append((index, oracle is not None))
            continue
        else:
            raise AssertionError(f"case {index}: empty result labeled {result.status.value}")
    print(f"seed={SEED} cases={CASES} classifications matched; preserved_counterexample=PASS; incomplete={inconclusive}")


if __name__ == "__main__":
    run()
