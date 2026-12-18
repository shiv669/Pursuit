"""Synthetic approval invalidation cases; values come from live store transitions."""

from pursuit_recovery_demo import approval_invalidation_sweep


def main():
    print("SYNTHETIC WHOLE-PLAN / COMMITMENT-ONLY / DEPENDENCY-SCOPED APPROVALS")
    for count in (3, 10, 20):
        cases = sorted({0, 1, max(2, count // 2), count})
        for changed in cases:
            result = approval_invalidation_sweep(count, changed)
            left, content, scoped = result["whole"], result["commitment"], result["participant"]
            assert all(row["initial_approval_requests"] == count for row in (left, content, scoped))
            assert scoped["approvals_invalidated"] == changed
            assert left["approvals_invalidated"] == count
            assert content["approvals_retained"] == count
            assert content["retained_with_stale_bound_assumptions"] == changed
            assert scoped["retained_with_stale_bound_assumptions"] == 0
            assert left["activation"] == content["activation"] == scoped["activation"] == "SUCCESS"
            print({"participants": count, "later_disruption_reaches": changed,
                   "whole_plan": left, "commitment_only": content, "dependency_scoped": scoped})


if __name__ == "__main__":
    main()
