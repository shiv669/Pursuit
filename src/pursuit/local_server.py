"""Localhost control room for the Pursuit recovery command processor."""

from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from enum import Enum
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse
from uuid import uuid4

from . import core as core
from . import recovery as recovery
from .commands import CommandError, EventNotFound, CommandProcessor
from .scenarios import wedding
from .repository import InMemoryRepository, decode, encode
from benchmarks.pursuit_recovery_demo import approval_invalidation_sweep, fair_approval_comparison
from .judge_demo import JudgeDemo

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
EVENT_ID = "winter-wedding-demo"
MAX_REQUEST_BYTES = 8192


def jsonable(value):
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {key: jsonable(val) for key, val in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    return value


class AwsCliAdapter:
    """Calls one configured Lambda with AWS CLI; credentials stay server side."""
    def __init__(self, function_name, region, timeout=20):
        if not function_name or not function_name.startswith("pursuit-") or any(ch.isspace() for ch in function_name):
            raise ValueError("AWS mode requires one configured Pursuit Lambda name")
        self.function_name, self.region, self.timeout = function_name, region, timeout
        self.aws = shutil.which("aws")
        if not self.aws:
            raise RuntimeError("AWS mode requires the AWS CLI on the server PATH")

    def call(self, command, event_id):
        message = ({"event_id": event_id, "type": "read_event"} if command.get("type") == "read_event"
                   else {"event_id": event_id, "command_id": str(uuid4()), "command": encode(command)})
        payload = json.dumps(message, separators=(",", ":"))
        with tempfile.TemporaryDirectory(prefix="pursuit-") as tempdir:
            inp, out = Path(tempdir) / "request.json", Path(tempdir) / "response.json"
            inp.write_text(payload, encoding="utf-8")
            argv = [self.aws, "lambda", "invoke", "--function-name", self.function_name,
                    "--region", self.region, "--no-cli-pager", "--cli-connect-timeout", "5",
                    "--cli-read-timeout", str(self.timeout), "--cli-binary-format", "raw-in-base64-out",
                    "--payload", f"fileb://{inp}", str(out)]
            try:
                result = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout + 5,
                                        check=False)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("AWS Lambda invocation timed out; no local fallback was attempted") from exc
            if result.returncode:
                raise RuntimeError(f"AWS CLI invocation failed ({result.returncode}): {result.stderr.strip()[:500]}")
            metadata = json.loads(result.stdout or "{}")
            if metadata.get("FunctionError"):
                body = out.read_text(encoding="utf-8") if out.exists() else ""
                raise RuntimeError(f"Lambda execution failed: {body[:500]}")
            if not out.exists():
                raise RuntimeError("AWS CLI returned without a Lambda payload")
            return json.loads(out.read_text(encoding="utf-8"))


class PursuitService:
    def __init__(self, mode="LOCAL", function_name=None, region="ap-southeast-2"):
        self.mode = mode.upper()
        self.local_processor = CommandProcessor(InMemoryRepository()) if self.mode == "LOCAL" else None
        self.aws = AwsCliAdapter(function_name, region) if self.mode == "AWS" else None
        if self.mode not in ("LOCAL", "AWS"):
            raise ValueError("mode must be LOCAL or AWS")
        self.region, self.function_name = region, function_name
        self.event_id = EVENT_ID

    def execute(self, command, event_id=None):
        event_id = event_id or self.event_id
        if self.mode == "LOCAL":
            return self.local_processor.execute(event_id, str(uuid4()), command)
        return self.aws.call(command, event_id)

    def read(self, event_id=None):
        event_id = event_id or self.event_id
        if self.mode == "LOCAL":
            try:
                return self.local_processor.read(event_id)
            except EventNotFound:
                return None
        result = self.aws.call({"type": "read_event"}, event_id)
        if isinstance(result, dict) and result.get("status") == "NOT_FOUND":
            return None
        return decode(result)

    def command(self, body):
        action = body.get("action")
        if action == "initialize":
            event, owners = wedding()
            return self.execute({"type": "create_event", "event": event, "participants": owners})
        if action == "import_event":
            event, owners = event_from_json(body.get("definition"))
            event_id = body.get("event_id") or f"pursuit-import-{uuid4().hex[:12]}"
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", event_id):
                raise ValueError("event_id may contain only letters, digits, '_' or '-' and be at most 64 characters")
            outcome = self.execute({"type": "create_event", "event": event, "participants": owners}, event_id)
            if outcome.get("status") == "CREATED" or self.read(event_id) is not None:
                self.event_id = event_id
            return outcome
        if action == "disruption":
            kind = body.get("kind")
            if kind == "shuttle_delay":
                delay = bounded_int(body.get("arrival"), 935, 901, 990)
                disruption = recovery.ObservedDisruption("shuttle-late", "arrival", 1,
                    ("arrival", "photos", "ceremony"), actual_start=delay)
            elif kind == "photographer_departure":
                deadline = bounded_int(body.get("deadline"), 980, 950, 1150)
                disruption = recovery.ObservedDisruption("photographer-departure", "resource:photographer", 2,
                    ("photos", "ceremony"), resource_windows=(("photographer", 900, deadline),
                    ("kitchen", 1100, 1130), ("venue", 1200, 1220)))
            else:
                raise ValueError("unsupported disruption type")
            return self.execute({"type": "record_disruption", "disruption": disruption})
        if action == "custom_disruption":
            state = self.read()
            if state is None:
                raise ValueError("initialize or import an event first")
            event = get_field(state, "event")
            kind = body.get("kind")
            activity_by_name = {a.name: a for a in event.activities}
            seed = set()
            if kind == "observed_start":
                target = body.get("activity")
                if target not in activity_by_name:
                    raise ValueError("select an activity from the current event")
                seed.add(target)
                assumption = f"observed:{target}"
                disruption = recovery.ObservedDisruption(
                    f"observation-{uuid4().hex[:8]}", assumption,
                    int(get_field(state, "assumptions", {}).get(assumption, 0)) + 1,
                    tuple(sorted(dependent_neighborhood(event, seed))),
                    actual_start=bounded_int(body.get("actual_start"), activity_by_name[target].start,
                                             0, 10_080), commitment_id=target)
            elif kind == "activity_window":
                target = body.get("activity")
                if target not in activity_by_name:
                    raise ValueError("select an activity from the current event")
                lo = bounded_int(body.get("start"), activity_by_name[target].window[0], 0, 10_080)
                hi = bounded_int(body.get("end"), activity_by_name[target].window[1], 1, 10_080)
                if lo >= hi:
                    raise ValueError("window end must be later than its start")
                seed.add(target)
                assumption = f"window:{target}"
                disruption = recovery.ObservedDisruption(
                    f"observation-{uuid4().hex[:8]}", assumption,
                    int(get_field(state, "assumptions", {}).get(assumption, 0)) + 1,
                    tuple(sorted(dependent_neighborhood(event, seed))), window_updates=((target, lo, hi),))
            elif kind == "resource_window":
                resource = body.get("resource")
                names = {name for name, _, _ in event.resource_windows}
                if resource not in names:
                    raise ValueError("select a resource with availability in the current event")
                lo = bounded_int(body.get("start"), 0, 0, 10_080)
                hi = bounded_int(body.get("end"), 1, 1, 10_080)
                if lo >= hi:
                    raise ValueError("resource availability end must be later than its start")
                seed.update(a.name for a in event.activities if resource in a.resources + a.alternatives)
                if not seed:
                    raise ValueError("no activity uses the selected resource")
                assumption = f"resource:{resource}"
                windows = tuple((r, a, b) for r, a, b in event.resource_windows if r != resource) + ((resource, lo, hi),)
                disruption = recovery.ObservedDisruption(
                    f"observation-{uuid4().hex[:8]}", assumption,
                    int(get_field(state, "assumptions", {}).get(assumption, 0)) + 1,
                    tuple(sorted(dependent_neighborhood(event, seed))), resource_windows=windows)
            else:
                raise ValueError("supported disruption types: observed_start, activity_window, resource_window")
            return self.execute({"type": "record_disruption", "disruption": disruption})
        if action == "proposal":
            return self.execute({"type": "generate_proposal", "proposal_id": f"recovery-{uuid4().hex[:8]}",
                                 "search_bound": 40000})
        if action == "approve":
            state = self.read()
            prop = find_proposal(state, body.get("proposal_id"))
            participant = body.get("participant")
            requirement = next((r for r in get_field(prop, "requirements")
                                if get_field(r, "participant") == participant), None)
            if not requirement:
                raise ValueError("participant has no assigned approval for this proposal")
            return self.execute({"type": "approve", "proposal_id": get_field(prop, "proposal_id"),
                "participant": participant, "content_hash": get_field(requirement, "content_hash"),
                "identity_mode": "SIMULATED_PARTICIPANT"})
        if action == "activate":
            return self.execute({"type": "activate", "proposal_id": body.get("proposal_id")})
        if action == "compare":
            count = bounded_int(body.get("count"), 20, 3, 20)
            affected_counts = sorted({0, 1, max(2, count // 2), count})
            sensitivity = [{"affected": number,
                            "results": approval_invalidation_sweep(count, number)}
                           for number in affected_counts]
            return {"status": "COMPUTED", "count": count,
                    "results": fair_approval_comparison(count), "sensitivity": sensitivity}
        raise ValueError("unsupported application action")


def event_from_json(definition):
    """Parse the deliberately small public event JSON shape into domain records."""
    if not isinstance(definition, dict) or set(definition) - {"name", "activities", "resource_windows", "participants"}:
        raise ValueError("event definition must contain only name, activities, resource_windows and participants")
    name = definition.get("name")
    raw_activities = definition.get("activities")
    raw_windows = definition.get("resource_windows", [])
    owners = definition.get("participants")
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ValueError("event name must be 1 to 100 characters")
    if not isinstance(raw_activities, list) or not 1 <= len(raw_activities) <= 80:
        raise ValueError("activities must contain between 1 and 80 entries")
    if not isinstance(raw_windows, list) or len(raw_windows) > 120:
        raise ValueError("resource_windows must be a list of at most 120 intervals")
    if not isinstance(owners, dict):
        raise ValueError("participants must map every activity name to a participant")
    allowed = {"name", "duration", "start", "window", "state", "deps", "resources", "alternatives", "consent_to_move", "change_prohibited"}
    activities = []
    for item in raw_activities:
        if not isinstance(item, dict) or set(item) - allowed:
            raise ValueError("each activity must use only supported Activity fields")
        try:
            if not isinstance(item.get("name"), str):
                raise ValueError("name must be text")
            for field in ("duration", "start"):
                if type(item.get(field)) is not int:
                    raise ValueError(f"{field} must be an integer")
            if not isinstance(item.get("window"), list) or len(item["window"]) != 2 or any(type(v) is not int for v in item["window"]):
                raise ValueError("window must be two integer boundaries")
            for field in ("deps", "resources", "alternatives"):
                if field in item and (not isinstance(item[field], list) or any(not isinstance(x, str) or not x for x in item[field])):
                    raise ValueError(f"{field} must be a list of nonempty names")
            for field in ("consent_to_move", "change_prohibited"):
                if field in item and type(item[field]) is not bool:
                    raise ValueError(f"{field} must be boolean")
            state = core.State(item.get("state", "PROPOSED"))
            window = item["window"]
            activity = core.Activity(
                name=item["name"], duration=item["duration"], start=item["start"],
                window=(window[0], window[1]), state=state,
                deps=tuple(item.get("deps", ())), resources=tuple(item.get("resources", ())),
                alternatives=tuple(item.get("alternatives", ())),
                consent_to_move=item.get("consent_to_move", True),
                change_prohibited=item.get("change_prohibited", False))
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise ValueError(f"invalid activity definition: {exc}") from exc
        if not activity.name or len(activity.name) > 80 or activity.duration <= 0:
            raise ValueError("activity name and duration are invalid")
        if len(activity.window) != 2 or activity.window[0] >= activity.window[1]:
            raise ValueError(f"activity {activity.name} has an invalid time window")
        if any(not isinstance(token, str) or not token for token in activity.deps + activity.resources + activity.alternatives):
            raise ValueError(f"activity {activity.name} has an invalid dependency or resource name")
        activities.append(activity)
    if len({a.name for a in activities}) != len(activities):
        raise ValueError("activity names must be unique")
    names = {a.name for a in activities}
    if set(owners) != names or any(not isinstance(person, str) or not person.strip() for person in owners.values()):
        raise ValueError("participants must assign exactly one nonempty participant to every activity")
    windows = []
    for row in raw_windows:
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError("each resource interval must be [resource, start, end]")
        resource, start, end = row
        if not isinstance(resource, str) or not resource or type(start) is not int or type(end) is not int or start >= end:
            raise ValueError("resource interval is invalid")
        windows.append((resource, start, end))
    event = core.Event(name.strip(), tuple(activities), tuple(windows))
    unknown = {dep for activity in activities for dep in activity.deps} - names
    if unknown:
        raise ValueError("unknown activity dependencies: " + ", ".join(sorted(unknown)))
    violations = core.validate(event, core.initial_plan(event))
    if violations:
        raise ValueError("initial event plan violates constraints: " + ", ".join(violations[:8]))
    return event, owners


def dependent_neighborhood(event, seeds):
    """Return disrupted activities plus their downstream dependency closure."""
    impacted = set(seeds)
    changed = True
    while changed:
        changed = False
        for activity in event.activities:
            if activity.name not in impacted and set(activity.deps) & impacted:
                impacted.add(activity.name)
                changed = True
    return impacted


def bounded_int(value, default, low, high):
    if value is None:
        return default
    number = int(value)
    if not low <= number <= high:
        raise ValueError(f"value must be between {low} and {high}")
    return number


def find_proposal(state, proposal_id):
    if not state or not proposal_id:
        raise ValueError("event or proposal not found")
    proposals = get_field(state, "proposals", [])
    for proposal in proposals:
        if get_field(proposal, "proposal_id") == proposal_id:
            return proposal
    raise ValueError("proposal not found")


def get_field(value, name, default=None):
    return value.get(name, default) if isinstance(value, dict) else getattr(value, name, default)


class Handler(BaseHTTPRequestHandler):
    service: PursuitService
    judge_demo: JudgeDemo

    def log_message(self, fmt, *args):
        print("[pursuit-http] " + fmt % args)

    def _send(self, status, value, content_type="application/json; charset=utf-8"):
        raw = value if isinstance(value, bytes) else json.dumps(jsonable(value), ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def _allowed_local_request(self):
        host = urlparse("//" + self.headers.get("Host", "")).hostname or ""
        host = host.lower()
        return self.client_address[0] in ("127.0.0.1", "::1") and host in ("localhost", "127.0.0.1", "::1")

    def _origin_allowed(self):
        origin = self.headers.get("Origin")
        if not origin:
            return True
        parsed = urlparse(origin)
        request_host = urlparse("//" + self.headers.get("Host", "")).hostname or ""
        return parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1") and parsed.hostname == request_host

    def do_GET(self):
        if not self._allowed_local_request():
            return self._send(403, {"error": "localhost only"})
        route = urlparse(self.path).path
        if route == "/api/judge-demo/state":
            if self.service.mode != "LOCAL":
                return self._send(403, {"error": "judge demo is available only in isolated LOCAL mode"})
            return self._send(200, self.judge_demo.state())
        if route == "/api/state":
            try:
                state = self.service.read()
                return self._send(200, {"mode": self.service.mode,
                    "event_status": "READY" if state is not None else "NOT_FOUND", "state": state,
                    "configuration": {"region": self.service.region,
                        "lambda": self.service.function_name if self.service.mode == "AWS" else None}})
            except Exception as exc:
                return self._send(502, {"mode": self.service.mode, "event_status": "ERROR",
                                        "error": str(exc), "state": None})
        static_files = {"/": WEB / "local-control-room.html", "/local-control-room.html": WEB / "local-control-room.html",
            "/js/http.js": WEB / "js" / "http.js", "/js/app.js": WEB / "js" / "app.js",
            "/css/style.css": WEB / "css" / "style.css", "/participant.html": WEB / "participant.html",
            "/js/participant.js": WEB / "js" / "participant.js",
            "/coordinator.html": WEB / "coordinator.html", "/js/coordinator.js": WEB / "js" / "coordinator.js",
            "/auth-config.js": WEB / "auth-config.js", "/judge.html": WEB / "judge.html",
            "/js/judge.js": WEB / "js" / "judge.js", "/js/judge-state.js": WEB / "js" / "judge-state.js",
            "/css/judge.css": WEB / "css" / "judge.css"}
        if route in static_files:
            file = static_files[route]
            if not file.is_file():
                message = "authentication configuration is not installed" if route == "/auth-config.js" else "not found"
                return self._send(404, {"error": message})
            return self._send(200, file.read_bytes(),
                "text/html; charset=utf-8" if file.suffix == ".html" else
                "text/javascript; charset=utf-8" if file.suffix == ".js" else "text/css; charset=utf-8")
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._allowed_local_request():
            return self._send(403, {"error": "localhost only"})
        route = urlparse(self.path).path
        if route == "/api/judge-demo/action":
            if self.service.mode != "LOCAL":
                return self._send(403, {"error": "judge demo is available only in isolated LOCAL mode"})
            if not self._origin_allowed():
                return self._send(403, {"error": "origin refused"})
            if self.headers.get_content_type() != "application/json":
                return self._send(415, {"error": "application/json required"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > MAX_REQUEST_BYTES:
                    raise ValueError("request body size is invalid")
                body = json.loads(self.rfile.read(length))
                outcome = self.judge_demo.act(body.get("action"), body.get("participant"), body.get("value"))
                return self._send(200, {"outcome": outcome, **self.judge_demo.state()})
            except (CommandError, ValueError, KeyError, TypeError) as exc:
                return self._send(400, {"error": str(exc), **self.judge_demo.state()})
            except Exception as exc:
                return self._send(500, {"error": str(exc), **self.judge_demo.state()})
        if route != "/api/action":
            return self._send(404, {"error": "not found"})
        if not self._origin_allowed():
            return self._send(403, {"error": "origin refused"})
        if self.headers.get_content_type() != "application/json":
            return self._send(415, {"error": "application/json required"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > MAX_REQUEST_BYTES:
                raise ValueError("request body size is invalid")
            body = json.loads(self.rfile.read(length))
            outcome = self.service.command(body)
            state = self.service.read()
            self._send(200, {"mode": self.service.mode,
                "event_status": "READY" if state is not None else "NOT_FOUND",
                "outcome": outcome, "state": state})
        except (CommandError, ValueError, KeyError, TypeError) as exc:
            try:
                state = self.service.read()
            except Exception as read_error:
                return self._send(502, {"mode": self.service.mode, "event_status": "ERROR",
                    "error": str(exc), "state_error": str(read_error), "state": None})
            self._send(400, {"mode": self.service.mode,
                "event_status": "READY" if state is not None else "NOT_FOUND",
                "error": str(exc), "state": state})
        except Exception as exc:
            self._send(502, {"mode": self.service.mode, "event_status": "ERROR",
                             "error": str(exc), "state": None})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("local", "aws"), default=os.getenv("PURSUIT_MODE", "local").lower())
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--region", default=os.getenv("AWS_REGION", "ap-southeast-2"))
    parser.add_argument("--function", default=os.getenv("PURSUIT_LAMBDA_NAME"))
    args = parser.parse_args()
    service = PursuitService(args.mode, args.function, args.region)
    Handler.service = service
    Handler.judge_demo = JudgeDemo()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    print(f"Pursuit control room: http://127.0.0.1:{args.port} | MODE={service.mode}")
    if service.mode == "AWS":
        print(f"AWS CLI adapter: Lambda {args.function} in {args.region}; no local fallback")
    server.serve_forever()


if __name__ == "__main__":
    main()
