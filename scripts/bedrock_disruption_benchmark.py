"""Live, opt-in Bedrock comparison against frozen synthetic examples."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pursuit.core import Activity, Event
from pursuit.disruption_language import interpret

MODELS = ("apac.amazon.nova-micro-v1:0", "apac.amazon.nova-lite-v1:0")
EVENTS = {
    "wedding": Event("Synthetic winter wedding", (
        Activity("arrival", 20, 900, (900, 1000)),
        Activity("photos", 20, 920, (920, 1100), deps=("arrival",), resources=("photographer",)),
        Activity("ceremony", 15, 990, (990, 1100), deps=("photos",))),
        (("photographer", 900, 1100),)),
    "warehouse": Event("Synthetic warehouse shift", (
        Activity("loading", 30, 900, (840, 1080), resources=("forklift",)),
        Activity("handoff", 15, 930, (900, 1140), deps=("loading",))),
        (("forklift", 840, 1080),)),
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-cost", action="store_true", help="authorize 38 live model calls")
    parser.add_argument("--region", default="ap-southeast-2")
    parser.add_argument("--profile", help="optional existing AWS CLI profile name; never a credential")
    parser.add_argument("--report", type=Path, default=Path.home() / "AppData/Local/Temp/pursuit-bedrock-benchmark.json")
    args = parser.parse_args()
    rows = json.loads((ROOT / "tests/fixtures/disruption_messages.json").read_text(encoding="utf-8"))
    if not args.confirm_cost:
        print(f"Not run. This benchmark makes {len(rows) * len(MODELS)} live Converse calls. "
              "Each call is capped at 180 output tokens; input includes a small event context. "
              "Nova APAC profiles can route inference across regions. Pass --confirm-cost to proceed.")
        return 2
    try:
        import boto3
        session = boto3.Session(profile_name=args.profile, region_name=args.region)
        client = session.client("bedrock-runtime",
                              config=__import__("botocore.config", fromlist=["Config"]).Config(
                                  connect_timeout=5, read_timeout=30, retries={"max_attempts": 1}))
    except Exception as exc:
        print(f"Bedrock client setup failed: {type(exc).__name__}", file=sys.stderr)
        return 2

    report = {"dataset": "synthetic-v1", "examples": len(rows), "region": args.region,
              "model_results": {}, "classification": "live AWS calls only"}
    for model in MODELS:
        tally = {"correct_extraction": 0, "correct_clarification": 0, "correct_refusal": 0,
                 "invalid_draft_for_non_draft": 0, "inference_errors": 0,
                 "latency_ms": [], "input_tokens": 0, "output_tokens": 0, "cases": []}
        for row in rows:
            started = time.perf_counter()
            try:
                result = interpret(client, row["message"], EVENTS[row["event"]], 7, model)
                tally["latency_ms"].append(result.latency_ms or round((time.perf_counter()-started)*1000))
                tally["input_tokens"] += result.input_tokens
                tally["output_tokens"] += result.output_tokens
                if row["decision"] == "DRAFT":
                    expected = {k: row[k] for k in ("kind", "target")}
                    if row["kind"] == "observed_start":
                        expected["actual_start"] = _minutes(row["start"])
                    else:
                        expected.update(start=_minutes(row["start"]), end=_minutes(row["end"]))
                    observed = result.draft or {}
                    okay = result.decision == "DRAFT" and all(observed.get(k) == v for k,v in expected.items())
                    tally["correct_extraction"] += int(okay)
                    tally["invalid_draft_for_non_draft"] += 0
                else:
                    okay = result.decision == row["decision"]
                    tally["correct_clarification"] += int(okay and row["decision"] == "CLARIFY")
                    tally["correct_refusal"] += int(okay and row["decision"] == "REFUSE")
                    tally["invalid_draft_for_non_draft"] += int(result.decision == "DRAFT")
                tally["cases"].append({"id": row["id"], "expected": row["decision"],
                                       "actual": result.decision,
                                       "match": bool(okay), "latency_ms": result.latency_ms,
                                       "input_tokens": result.input_tokens,
                                       "output_tokens": result.output_tokens})
            except Exception as exc:
                tally["inference_errors"] += 1
                tally["cases"].append({"id": row["id"], "error_type": type(exc).__name__})
        tally["mean_latency_ms"] = round(sum(tally["latency_ms"])/len(tally["latency_ms"])) if tally["latency_ms"] else None
        tally.pop("latency_ms")
        report["model_results"][model] = tally
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Wrote sanitized results to {args.report}")
    for model, result in report["model_results"].items():
        print(model, json.dumps({k:v for k,v in result.items() if k != "cases"}, sort_keys=True))
    return 0 if all(not r["inference_errors"] for r in report["model_results"].values()) else 1


def _minutes(value):
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


if __name__ == "__main__":
    raise SystemExit(main())
