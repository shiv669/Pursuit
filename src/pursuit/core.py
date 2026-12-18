"""Deterministic, bounded recovery search for small commitment sets."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum
from itertools import product


class State(str, Enum):
    PROPOSED = "PROPOSED"
    ACCEPTED = "ACCEPTED"
    STARTED = "STARTED"
    IRREVERSIBLE = "IRREVERSIBLE"
    COMPLETED = "COMPLETED"


class SearchStatus(str, Enum):
    FEASIBLE = "FEASIBLE"
    OPTIMAL = "OPTIMAL"
    INFEASIBLE = "INFEASIBLE"
    SEARCH_EXHAUSTED = "SEARCH_EXHAUSTED"


@dataclass(frozen=True)
class Activity:
    name: str
    duration: int
    start: int
    window: tuple[int, int]
    state: State = State.PROPOSED
    deps: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    consent_to_move: bool = True
    change_prohibited: bool = False


@dataclass(frozen=True)
class Event:
    name: str
    activities: tuple[Activity, ...]
    # (resource, available_from, available_until), half-open endpoints.
    resource_windows: tuple[tuple[str, int, int], ...] = ()
    disruption: tuple[str, int] | None = None
    # Observed reality overrides the baseline and is mandatory in every candidate.
    observed_starts: tuple[tuple[str, int], ...] = ()
    affected_activities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Plan:
    starts: tuple[tuple[str, int], ...]
    assignments: tuple[tuple[str, str], ...]

    def start_map(self) -> dict[str, int]:
        return dict(self.starts)

    def resource_map(self) -> dict[str, str]:
        return dict(self.assignments)


@dataclass(frozen=True)
class SearchResult:
    status: SearchStatus
    plan: Plan | None
    explored: int
    objective: tuple[int, int, int, int] | None


@dataclass(frozen=True)
class LocalSearchResult:
    result: SearchResult
    neighborhood: tuple[str, ...]
    expansion_rounds: int


def initial_plan(event: Event) -> Plan:
    return Plan(tuple((a.name, a.start) for a in event.activities),
                tuple((a.name, a.resources[0]) for a in event.activities if a.resources))


def _resource_fits(event: Event, resource: str, start: int, end: int) -> bool:
    return any(r == resource and lo <= start and end <= hi for r, lo, hi in event.resource_windows)


def validate(event: Event, plan: Plan) -> list[str]:
    acts = {a.name: a for a in event.activities}
    starts, resources = plan.start_map(), plan.resource_map()
    errors: list[str] = []
    if set(starts) != set(acts):
        return ["activity set changed"]
    observed = dict(event.observed_starts)
    if event.disruption:
        name, earliest = event.disruption
        observed.setdefault(name, earliest)
    for name, actual in observed.items():
        if starts.get(name) != actual:
            errors.append(f"observed:{name}")
    for a in event.activities:
        t = starts[a.name]
        if t < a.window[0] or t + a.duration > a.window[1]:
            errors.append(f"window:{a.name}")
        for dep in a.deps:
            if dep not in starts or starts[dep] + acts[dep].duration > t:
                errors.append(f"dependency:{dep}->{a.name}")
        if a.resources:
            r = resources.get(a.name)
            if r not in a.resources + a.alternatives:
                errors.append(f"resource_missing:{a.name}")
            elif not _resource_fits(event, r, t, t + a.duration):
                errors.append(f"resource_window:{a.name}:{r}")
        elif a.name in resources:
            errors.append(f"unexpected_resource:{a.name}")
        if a.change_prohibited and t != a.start:
            errors.append(f"change_prohibited:{a.name}")
        if a.state in (State.IRREVERSIBLE, State.COMPLETED) and t != a.start:
            errors.append(f"protected:{a.name}")
        if a.state == State.STARTED and a.name not in observed and t != a.start:
            errors.append(f"started:{a.name}")
    for i, left in enumerate(event.activities):
        if left.name not in resources:
            continue
        for right in event.activities[i + 1:]:
            if resources.get(left.name) != resources.get(right.name):
                continue
            ls, rs = starts[left.name], starts[right.name]
            if ls < rs + right.duration and rs < ls + left.duration:
                errors.append(f"resource_overlap:{left.name}:{right.name}")
    return errors


def objective(event: Event, plan: Plan) -> tuple[int, int, int, int]:
    before, after = initial_plan(event).start_map(), plan.start_map()
    before_resources, after_resources = initial_plan(event).resource_map(), plan.resource_map()
    observed = dict(event.observed_starts)
    if event.disruption:
        observed.setdefault(event.disruption[0], event.disruption[1])
    unavoidable = sum(before[n] != t for n, t in observed.items())
    accepted_additional = sum(a.state == State.ACCEPTED and a.name not in observed and
                              (before[a.name] != after[a.name] or before_resources.get(a.name) != after_resources.get(a.name))
                              for a in event.activities)
    additional = sum(a.name not in observed and (before[a.name] != after[a.name] or
                      before_resources.get(a.name) != after_resources.get(a.name)) for a in event.activities)
    delay = sum(max(0, after[a.name] - before[a.name]) for a in event.activities if a.name not in observed)
    return unavoidable, accepted_additional, additional, delay


def make_plan(event: Event, starts: dict[str, int], assignments: dict[str, str]) -> Plan:
    return Plan(tuple(sorted(starts.items())), tuple(sorted(assignments.items())))


def _search(event: Event, bound: int | None) -> SearchResult:
    acts = event.activities
    observed = dict(event.observed_starts)
    if event.disruption:
        observed.setdefault(event.disruption[0], event.disruption[1])
    base_resources = initial_plan(event).resource_map()
    resource_domains = []
    time_domains = []
    for a in acts:
        if a.name in observed:
            times = [observed[a.name]]
        elif a.change_prohibited or a.state in (State.COMPLETED, State.IRREVERSIBLE, State.STARTED):
            times = [a.start]
        elif a.change_prohibited:
            times = [a.start]
        else:
            times = sorted(range(a.window[0], a.window[1] - a.duration + 1),
                           key=lambda t: (abs(t - a.start), t))
        time_domains.append(times)
        resources = [base_resources[a.name]] if a.name in base_resources else [None]
        if a.name in base_resources and a.name not in observed and not a.change_prohibited and a.state not in (State.COMPLETED, State.IRREVERSIBLE, State.STARTED):
            resources += [r for r in a.alternatives if r not in resources]
        resource_domains.append(resources)

    domains = [list(product(ts, rs)) for ts, rs in zip(time_domains, resource_domains)]
    by_name = {a.name: a for a in acts}
    index = {a.name: i for i, a in enumerate(acts)}
    degree = {a.name: len(a.deps) + sum(a.name in other.deps for other in acts) for a in acts}
    order = sorted(range(len(acts)), key=lambda i: (
        0 if acts[i].name in observed else (1 if len(domains[i]) > 1 else 2),
        len(domains[i]), -degree[acts[i].name], i))
    limit = None if bound is None else max(0, bound)
    explored, best, best_score, complete = 0, None, None, True
    starts: dict[str, int] = {}
    assignments: dict[str, str] = {}

    def partial_ok(activity: Activity, start: int, resource: str | None) -> bool:
        end = start + activity.duration
        if start < activity.window[0] or end > activity.window[1]:
            return False
        if activity.name in observed and start != observed[activity.name]:
            return False
        if activity.change_prohibited and start != activity.start:
            return False
        if activity.state in (State.COMPLETED, State.IRREVERSIBLE, State.STARTED) and activity.name not in observed and start != activity.start:
            return False
        if activity.resources and (resource not in activity.resources + activity.alternatives or not _resource_fits(event, resource, start, end)):
            return False
        for dep in activity.deps:
            if dep in starts and starts[dep] + by_name[dep].duration > start:
                return False
        for other_name, other_start in starts.items():
            if resource is not None and assignments.get(other_name) == resource:
                other = by_name[other_name]
                if start < other_start + other.duration and other_start < end:
                    return False
            if activity.name in by_name[other_name].deps and end > other_start:
                return False
        return True

    def walk(position: int) -> None:
        nonlocal explored, best, best_score, complete
        if limit is not None and explored >= limit:
            complete = False
            return
        if position == len(order):
            candidate = make_plan(event, starts, assignments)
            if validate(event, candidate):
                return
            score = objective(event, candidate)
            if best_score is None or score < best_score:
                best, best_score = candidate, score
            return
        i = order[position]
        activity = acts[i]
        for start, resource in domains[i]:
            if limit is not None and explored >= limit:
                complete = False
                return
            explored += 1
            if not partial_ok(activity, start, resource):
                continue
            starts[activity.name] = start
            if resource is not None:
                assignments[activity.name] = resource
            walk(position + 1)
            starts.pop(activity.name, None)
            assignments.pop(activity.name, None)
            if not complete:
                return

    walk(0)
    exhausted = not complete
    if best is not None:
        status = SearchStatus.FEASIBLE if exhausted else SearchStatus.OPTIMAL
    else:
        status = SearchStatus.SEARCH_EXHAUSTED if exhausted else SearchStatus.INFEASIBLE
    return SearchResult(status, best, explored, best_score)


def global_recompute(event: Event, bound: int | None = None) -> SearchResult:
    """Enumerate the same complete search space used by compatibility wrappers."""
    return _search(event, bound)


def branch_recovery(event: Event, bound: int = 12000) -> SearchResult:
    """Compatibility alias; this is not a distinct branching algorithm."""
    return _search(event, bound)


def localized_recovery(event: Event, bound: int = 20000) -> LocalSearchResult:
    """Search a disruption neighborhood, freezing the rest as boundary conditions."""
    names = {a.name for a in event.activities}
    graph = {name: set() for name in names}
    by_name = {a.name: a for a in event.activities}
    for activity in event.activities:
        for dep in activity.deps:
            if dep in names:
                graph[activity.name].add(dep)
                graph[dep].add(activity.name)
    buckets: dict[str, list[str]] = {}
    for activity in event.activities:
        for resource in set(activity.resources + activity.alternatives):
            buckets.setdefault(resource, []).append(activity.name)
    for members in buckets.values():
        for left in members:
            graph[left].update(x for x in members if x != left)
    seed = set(dict(event.observed_starts)) | set(event.affected_activities)
    if event.disruption:
        seed.add(event.disruption[0])
    if not seed:
        seed = set(names)
    seed &= names
    if not seed:
        seed = set(names)
    neighborhood = set(seed)
    remaining = max(0, bound)
    explored = 0
    rounds = 0
    best: Plan | None = None
    best_obj = None
    while True:
        fixed_activities = tuple(
            activity if activity.name in neighborhood else
            replace(activity, window=(activity.start, activity.start + activity.duration))
            for activity in event.activities
        )
        local_event = replace(event, activities=fixed_activities)
        allocation = max(1, remaining // 4)
        result = _search(local_event, allocation)
        explored += result.explored
        remaining -= result.explored
        if result.plan is not None:
            # Every leaf was validated against every original activity and resource.
            status = SearchStatus.OPTIMAL if neighborhood == names and result.status == SearchStatus.OPTIMAL else SearchStatus.FEASIBLE
            return LocalSearchResult(SearchResult(status, result.plan, explored, objective(event, result.plan)),
                                     tuple(sorted(neighborhood)), rounds)
        if remaining <= 0:
            return LocalSearchResult(SearchResult(SearchStatus.SEARCH_EXHAUSTED, best, explored, best_obj),
                                     tuple(sorted(neighborhood)), rounds)
        frontier = set().union(*(graph[n] for n in neighborhood)) - neighborhood
        # A closed neighborhood only proves local failure. Expand the remainder
        # before claiming global infeasibility, especially when the accepted
        # boundary plan already contains an unrelated violation.
        if not frontier and neighborhood != names:
            frontier = names - neighborhood
        if not frontier:
            final_status = SearchStatus.SEARCH_EXHAUSTED if result.status == SearchStatus.SEARCH_EXHAUSTED else SearchStatus.INFEASIBLE
            return LocalSearchResult(SearchResult(final_status, best, explored, best_obj),
                                     tuple(sorted(neighborhood)), rounds)
        neighborhood.update(frontier)
        rounds += 1
        if neighborhood == names and remaining <= 0:
            return LocalSearchResult(SearchResult(SearchStatus.SEARCH_EXHAUSTED, best, explored, best_obj),
                                     tuple(sorted(neighborhood)), rounds)


def reference_search(event: Event) -> Plan | None:
    result = _search(event, None)
    return result.plan


def cases() -> list[tuple[Event, str, str]]:
    return [
        (Event("absorb", (Activity("setup", 2, 0, (0, 8), State.COMPLETED), Activity("ceremony", 2, 2, (2, 10), State.ACCEPTED, ("setup",)), Activity("meal", 2, 4, (4, 12), State.PROPOSED, ("ceremony",))), disruption=("ceremony", 2)), "feasible", "The delay is already absorbed by existing slack; later commitments stay unchanged."),
        (Event("vendor", (Activity("setup", 1, 0, (0, 6), State.COMPLETED), Activity("flowers", 2, 1, (1, 8), State.ACCEPTED, ("setup",), ("vendor",)), Activity("ceremony", 1, 3, (3, 9), State.ACCEPTED, ("flowers",))), resource_windows=(("vendor", 1, 5),), disruption=("setup", 2)), "infeasible", "Moving the whole chain misses the vendor window; completed setup cannot move."),
        (Event("started", (Activity("arrival", 1, 0, (0, 6), State.STARTED), Activity("meal", 2, 1, (1, 8), State.ACCEPTED, ("arrival",)), Activity("dance", 1, 4, (3, 10), State.PROPOSED, ("meal",))), disruption=("meal", 2)), "feasible", "Started arrival stays fixed; downstream activities recover."),
        (Event("impossible", (Activity("altar", 2, 0, (0, 2), State.IRREVERSIBLE), Activity("vows", 1, 2, (2, 4), State.ACCEPTED, ("altar",))), disruption=("altar", 3)), "infeasible", "No plan can satisfy disruption and protected placement."),
        (Event("branch", (Activity("prep", 1, 0, (0, 5), State.COMPLETED), Activity("vendor_setup", 2, 1, (1, 7), State.ACCEPTED, ("prep",), ("v",)), Activity("ceremony", 1, 3, (3, 8), State.ACCEPTED, ("vendor_setup",))), resource_windows=(("v", 1, 5),), disruption=("ceremony", 4)), "feasible", "Moving vendor_setup fails its narrow resource window; preserving it and moving ceremony succeeds."),
    ]


if __name__ == "__main__":
    for event, expected, rationale in cases():
        print(f"\nCASE {event.name}: expected={expected}; predeclared={rationale}")
        for label, result in (("global", global_recompute(event)), ("branch", branch_recovery(event))):
            print(f"  {label}: status={result.status.value} explored={result.explored} objective={result.objective} plan={result.plan}")
        print(f"  reference_feasible={reference_search(event) is not None}")
