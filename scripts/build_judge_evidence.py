"""Record one synthetic judge run from Pursuit's production command boundary."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from pursuit.judge_demo import JudgeDemo
from pursuit.local_server import jsonable
from benchmarks.pursuit_recovery_demo import approval_invalidation_sweep, fair_approval_comparison


def build_recording():
    demo = JudgeDemo()
    trace = []
    sequence = [
        ("start", None), ("arrival", None), ("propose_first", None),
        ("approve", "shuttle"), ("approve", "photographer"),
        ("photography_window", None), ("propose_second", None),
        ("activate_old", None), ("activate_current", None),
        ("approve", "photographer"), ("activate_current", None),
        ("impossible", None), ("compare", None),
    ]
    for action, participant in sequence:
        outcome = demo.act(action, participant)
        trace.append({"action": action, "participant": participant,
                      "outcome": jsonable(outcome),
                      "state": jsonable(demo.state()["state"])})
    sweep = {str(count): jsonable(approval_invalidation_sweep(20, count))
             for count in (0, 1, 10, 20)}
    return {"recording_type": "REAL_ENGINE_SYNTHETIC_EXECUTION",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "execution_mode": "LOCAL_SYNTHETIC",
            "description": "Recorded command processor and benchmark run; not live AWS or authenticated participant activity.",
            "event_id": demo.event_id, "steps": trace,
            "comparison": jsonable(fair_approval_comparison(20)),
            "affected_participant_sweep": sweep}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "web" / "judge-evidence.json")
    args = parser.parse_args()
    artifact = build_recording()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
    print(f"Recorded {len(artifact['steps'])} production command steps and benchmark scenarios to {args.output}")


if __name__ == "__main__":
    main()
