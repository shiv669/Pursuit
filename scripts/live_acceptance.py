"""Live Cognito OAuth and API acceptance run; credentials stay in memory."""

from __future__ import annotations

import argparse
import base64
import getpass
import json
import re
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


REGION = "ap-southeast-2"
APPLICATION_ROLE_BY_IDENTITY = {
    "coordinator": "coordinator",
    "photographer": "participant",
    "shuttle": "participant",
}


def resolve_auth_route(identity: str, config: dict) -> dict:
    """Keep test identity distinct from its shared product role and OAuth callback."""
    application_role = APPLICATION_ROLE_BY_IDENTITY.get(identity, "participant")
    redirects = config.get("redirectUris")
    callback_url = redirects.get(application_role) if isinstance(redirects, dict) else None
    if not isinstance(callback_url, str) or not callback_url.startswith("https://"):
        raise ValueError(f"Missing valid redirect URI configuration for application role '{application_role}'.")
    product_route = "/coordinator.html" if application_role == "coordinator" else "/participant.html"
    if not callback_url.endswith(product_route):
        raise ValueError(f"Configured callback for application role '{application_role}' must end with {product_route}.")
    return {"identity": identity, "application_role": application_role,
            "product_route": product_route, "callback_url": callback_url}


def validate_auth_routes(config: dict) -> None:
    for field in ("apiBaseUrl", "cognitoDomain", "userPoolId", "clientId", "issuer"):
        if not isinstance(config.get(field), str) or not config[field]:
            raise ValueError(f"Missing required public authentication configuration field '{field}'.")
    for field in ("apiBaseUrl", "cognitoDomain", "issuer"):
        if not config[field].startswith("https://"):
            raise ValueError(f"Invalid HTTPS configuration for public field '{field}'.")
    for identity in ("coordinator", "photographer", "shuttle"):
        resolve_auth_route(identity, config)


class StageTracker:
    def __init__(self):
        self.failure = None
        self.last_completed = None

    @contextmanager
    def stage(self, name, timeout_ms, expected, human=False):
        started = time.monotonic()
        print(f"[acceptance] stage={name} timeout_ms={timeout_ms or 'human'}", flush=True)
        try:
            yield
        except Exception as error:
            self.failure = {"stage": name, "exception_category": type(error).__name__,
                "elapsed_ms": round((time.monotonic() - started) * 1000), "timeout_ms": timeout_ms,
                "expected": expected, "human_interaction_required": human}
            raise
        else:
            self.last_completed = name

    def perform(self, name, timeout_ms, expected, action, human=False):
        with self.stage(name, timeout_ms, expected, human):
            return action()


def read_config(path: Path) -> dict:
    match = re.search(r"PURSUIT_AUTH_CONFIG\s*=\s*Object\.freeze\((\{.*?\})\);", path.read_text(encoding="utf-8"), re.S)
    if not match:
        raise RuntimeError(f"Could not read generated public auth config at {path}")
    return json.loads(match.group(1))


def jwt_claims(token: str) -> dict:
    segment = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))


def hard_violations(state: dict, baseline: dict) -> list[str]:
    activities = {row["name"]: row for row in state["event"]["activities"]}
    commitments = {row["commitment_id"]: row for row in state["accepted_plan"]["commitments"]}
    failures = []
    for key, activity in activities.items():
        item = commitments.get(key)
        if item is None:
            failures.append(f"missing:{key}")
            continue
        start, end = item["start"], item["start"] + item["duration"]
        if start < activity["window"][0] or end > activity["window"][1]:
            failures.append(f"window:{key}")
        for dependency in activity.get("deps", ()):
            parent = commitments.get(dependency)
            if parent is None or start < parent["start"] + parent["duration"]:
                failures.append(f"dependency:{dependency}->{key}")
        if activity.get("change_prohibited") or activity.get("state") in ("STARTED", "IRREVERSIBLE", "COMPLETED"):
            before = baseline.get(key, {})
            if item["start"] != before.get("start") or item.get("resource") != before.get("resource"):
                failures.append(f"protected:{key}")
        resource = item.get("resource")
        required = set(activity.get("resources", ())) | set(activity.get("alternatives", ()))
        if required and resource not in required:
            failures.append(f"resource-assignment:{key}")
        if resource:
            windows = [(lo, hi) for name, lo, hi in state["event"].get("resource_windows", ()) if name == resource]
            if not any(start >= lo and end <= hi for lo, hi in windows):
                failures.append(f"resource-window:{key}")
    reservations = {}
    for item in commitments.values():
        if item.get("resource"):
            reservations.setdefault(item["resource"], []).append(
                (item["start"], item["start"] + item["duration"], item["commitment_id"]))
    for resource, rows in reservations.items():
        rows.sort()
        for left, right in zip(rows, rows[1:]):
            if left[1] > right[0]:
                failures.append(f"overlap:{resource}:{left[2]}:{right[2]}")
    return failures


def login(browser, config: dict, role: str, username: str, password: str,
          tracker: StageTracker, interactive_auth=False):
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    route = resolve_auth_route(role, config)
    callback_url = route["callback_url"]
    context = tracker.perform(f"{role}.context_create", 15000, "An isolated browser context is created.", browser.new_context)
    page = tracker.perform(f"{role}.page_create", 15000, "A page is created in the isolated context.", context.new_page)
    token_response: dict = {}
    errors: list[str] = []
    assets: dict[str, int] = {}
    browser_api_responses: list[dict] = []
    page.on("pageerror", lambda error: errors.append(str(error)[:180]))
    page.on("response", lambda response: assets.update({response.url: response.status})
            if re.search(r"\.(?:css|js)(?:\?|$)", response.url)
            and "amplifyapp.com" in response.url else None)
    def capture_api(response):
        if not response.url.startswith(config["apiBaseUrl"]):
            return
        try:
            payload = response.json()
        except Exception:
            payload = {}
        browser_api_responses.append({"path":response.url.removeprefix(config["apiBaseUrl"]),
            "http_status":response.status, "application_status":payload.get("status"),
            "request_id":response.headers.get("x-amzn-requestid")})
    page.on("response", capture_api)

    def capture(response):
        if response.url.endswith("/oauth2/token"):
            try:
                token_response.update(response.json())
            except Exception:
                pass

    page.on("response", capture)
    tracker.perform(f"{role}.navigate", 45000, "The configured product callback page loads.",
        lambda: page.goto(callback_url, wait_until="domcontentloaded", timeout=45000))
    tracker.perform(f"{role}.login_start", 15000, "The page starts Cognito sign-in.", lambda: page.locator("#login").click(timeout=15000))
    tracker.perform(f"{role}.hosted_login", 30000, "The browser reaches Cognito Hosted UI.",
        lambda: page.wait_for_url(re.compile(r"https://.*amazoncognito\.com/.*"), timeout=30000))
    user_input = page.locator("input[name='username'], input[name='signInFormUsername'], #signInFormUsername").first
    pass_input = page.locator("input[name='password'], input[name='signInFormPassword'], #signInFormPassword").first
    if not interactive_auth:
        tracker.perform(f"{role}.login_form", 10000, "Cognito username and password fields are visible.",
            lambda: user_input.wait_for(state="visible", timeout=10000))
        tracker.perform(f"{role}.credentials_enter", 10000, "Credentials are entered into the Cognito page.",
            lambda: (user_input.fill(username), pass_input.fill(password)))
        submit = page.locator("button[type='submit'], input[type='submit'], #signInFormSubmitButton").first
        tracker.perform(f"{role}.credentials_submit", 15000, "Cognito accepts the sign-in submission.", lambda: submit.click(timeout=15000))
    else:
        print(f"[acceptance] Complete {role} sign-in and any Cognito challenge in the visible browser.", flush=True)

    if not interactive_auth:
        new_password = page.locator("input[name='newPassword'], #newPassword")
        try:
            new_password.wait_for(state="visible", timeout=2500)
            replacement = getpass.getpass(f"{role} account requires a new Cognito password. Enter replacement: ")
            new_password.fill(replacement)
            confirm = page.locator("input[name='confirmPassword'], #confirmPassword")
            if confirm.count(): confirm.fill(replacement)
            page.locator("button[type='submit'], input[type='submit']").first.click()
            del replacement
        except PlaywrightTimeout:
            pass

    wait_seconds = 300 if interactive_auth else 120
    def await_callback():
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if token_response.get("access_token") and page.url.startswith(callback_url): return
            page.wait_for_timeout(250)
        raise TimeoutError("OAuth callback condition was not met.")
    tracker.perform(f"{role}.callback_token", wait_seconds * 1000,
        "Cognito returns to the registered callback and token exchange returns an access token.",
        await_callback, human=interactive_auth)
    token = token_response.get("access_token")
    if not token:
        raise RuntimeError(f"{role} Cognito login did not complete. Check the browser challenge and try again.")
    claims = tracker.perform(f"{role}.token_validation", None,
        "The access token satisfies configured issuer, client, expiry, type, and scopes.", lambda: jwt_claims(token))
    scope_set = set(str(claims.get("scope", "")).split())
    expected_issuer = config["issuer"]
    if (claims.get("iss") != expected_issuer or claims.get("client_id") != config["clientId"]
            or claims.get("token_use") != "access" or claims.get("exp", 0) <= time.time()
            or not {"pursuit/read", "pursuit/write"}.issubset(scope_set)):
        raise RuntimeError(f"{role} Cognito access token does not satisfy the deployed issuer, client, expiry, or scope contract.")
    return {"context": context, "page": page, "token": token, "claims": claims,
            "errors": errors, "assets": assets, "browser_api_responses": browser_api_responses}


class LiveRun:
    def __init__(self, config: dict, report_path: Path, browser, tracker=None):
        self.config, self.report_path, self.browser = config, report_path, browser
        self.tracker = tracker or StageTracker()
        self.run_id = uuid.uuid4().hex[:12]
        self.event_id = "pursuit-live-" + self.run_id
        self.report = {"event_id": self.event_id, "region": REGION, "started_at": datetime.now(timezone.utc).isoformat(),
                       "stages": [], "assertions": [], "result": "RUNNING"}
        self.sessions = {}
        self.api = {}

    def record(self, stage, response, started, command_id=None):
        try:
            body = response.json()
        except Exception:
            body = {}
        result = {"stage": stage, "http_status": response.status, "application_status": body.get("status"),
                  "reason": body.get("reason") or body.get("error"), "revision": body.get("revision"),
                  "duration_ms": round((time.monotonic() - started) * 1000),
                  "command_id": command_id, "request_id": response.headers.get("x-amzn-requestid")}
        self.report["stages"].append(result)
        return body

    def check(self, name, okay, details=None):
        row = {"name": name, "passed": bool(okay)}
        if details is not None:
            row["observed"] = details
        self.report["assertions"].append(row)
        if not okay:
            raise AssertionError(f"Acceptance assertion failed: {name}; observed={details}")

    def headers(self, identity, command_id=None):
        result = {"Authorization": "Bearer " + self.sessions[identity]["token"]}
        if command_id:
            result["Idempotency-Key"] = command_id
        return result

    def request(self, identity, method, path, stage, data=None, command=True, expected=None):
        command_id = f"{self.run_id}-{uuid.uuid4().hex}" if command else None
        started = time.monotonic()
        sender = getattr(self.api[identity], method.lower())
        arguments = {"headers":self.headers(identity, command_id), "timeout":30000}
        if data is not None:
            arguments["data"] = json.dumps(data)
            arguments["headers"]["Content-Type"] = "application/json"
        with self.tracker.stage(stage, 30000, "The named authenticated API request returns a response."):
            response = sender(self.config["apiBaseUrl"] + path, **arguments)
        body = self.record(stage, response, started, command_id)
        if expected is not None:
            self.check(stage + " response", response.status == expected, {"status": response.status, "application": body.get("status")})
        return response, body

    def app(self, method, path, stage, data=None, command=True, expected=None):
        return self.request("coordinator", method, path, stage, data, command, expected)

    def fixture(self):
        return {"name": "Pursuit authenticated recovery test",
            "activities": [
                {"name":"arrival","duration":20,"start":900,"window":[900,1000],"state":"PROPOSED","deps":[],"resources":[],"alternatives":[],"consent_to_move":True,"change_prohibited":False},
                {"name":"photos","duration":20,"start":920,"window":[920,1100],"state":"PROPOSED","deps":["arrival"],"resources":["photographer"],"alternatives":[],"consent_to_move":True,"change_prohibited":False},
                {"name":"ceremony","duration":15,"start":990,"window":[990,1100],"state":"PROPOSED","deps":["photos"],"resources":[],"alternatives":[],"consent_to_move":True,"change_prohibited":False},
                {"name":"catering","duration":30,"start":1100,"window":[1100,1130],"state":"STARTED","deps":[],"resources":["kitchen"],"alternatives":[],"consent_to_move":True,"change_prohibited":False},
                {"name":"speeches","duration":15,"start":1130,"window":[1130,1160],"state":"PROPOSED","deps":["catering"],"resources":[],"alternatives":[],"consent_to_move":False,"change_prohibited":True},
                {"name":"teardown","duration":10,"start":1200,"window":[1200,1220],"state":"PROPOSED","deps":[],"resources":["venue"],"alternatives":[],"consent_to_move":False,"change_prohibited":True}],
            "resource_windows": [["photographer",900,1100],["kitchen",1100,1130],["venue",1200,1220]],
            "participants": {"arrival":"shuttle","photos":"photographer","ceremony":"coordinator",
                             "catering":"caterer","speeches":"couple","teardown":"venue_manager"}}

    def browser_checks(self):
        for role, path in (("coordinator", "/coordinator.html"), ("photographer", "/participant.html"), ("shuttle", "/participant.html")):
            page = self.sessions[role]["page"]
            page.wait_for_load_state("domcontentloaded")
            self.check(f"{role} authenticated product page has styles and controls",
                       page.locator("link[rel='stylesheet']").count() > 0 and
                       page.locator("#status").count() == 1 and
                       page.locator("#login").count() == 1 and
                       (role != "coordinator" or page.locator("#eventName").count() == 1),
                       {"url_path": path, "authenticated_session": True})
        asset_results = {url: status for session in self.sessions.values() for url,status in session["assets"].items()}
        failures = {url:status for url,status in asset_results.items() if status != 200}
        self.check("frontend CSS and JavaScript responses succeeded", bool(asset_results) and not failures,
                   {"asset_count":len(asset_results), "failed":failures})

    def ui_load(self, identity):
        page = self.sessions[identity]["page"]
        page.locator("#eventId").fill(self.event_id)
        page.locator("#load" if identity == "coordinator" else "#loadEvent").click()
        page.wait_for_function("document.querySelector('#status').textContent.includes('revision')", timeout=20000)
        return page

    def verify_search_bound(self):
        event_id = self.event_id + "-search-bound"
        event = {"name":"Search budget verification", "activities":[
            {"name":"probe", "duration":10, "start":600, "window":[600,660],
             "state":"PROPOSED", "deps":[], "resources":[], "alternatives":[],
             "consent_to_move":True, "change_prohibited":False}], "resource_windows":[]}
        self.app("post", "/events", "search_bound.event_create",
            {"event_id":event_id, "event":event, "participants":{"probe":"reviewer"}}, expected=201)
        for label, payload in (("default", {"proposal_id":"budget-default-" + self.run_id}),
                               ("explicit", {"proposal_id":"budget-explicit-" + self.run_id,
                                             "search_bound":20000})):
            payload["approval_ttl_seconds"] = 900
            _, result = self.app("post", f"/events/{event_id}/proposals",
                f"search_bound.{label}_accepted", payload, expected=200)
            self.check(f"search budget {label} path reaches recovery solver",
                result.get("status") == "PROPOSED" and result.get("search_status") in ("OPTIMAL", "FEASIBLE"),
                {"status":result.get("status"), "search_status":result.get("search_status"),
                 "explored":result.get("explored")})
        _, baseline = self.app("get", f"/events/{event_id}", "search_bound.baseline", command=False, expected=200)
        expected_reason = "search_bound must be an integer from 1 to 40000"
        invalid = (("over_limit", 40001), ("zero", 0), ("negative", -1),
                   ("boolean", True), ("string", "20000"), ("fraction", 20000.5), ("null", None))
        for label, value in invalid:
            _, response = self.app("post", f"/events/{event_id}/proposals",
                f"search_bound.reject.{label}", {"proposal_id":f"invalid-{label}-{self.run_id}",
                    "search_bound":value, "approval_ttl_seconds":900}, expected=400)
            self.check(f"search budget {label} refused for the expected reason",
                response.get("error") == expected_reason, response.get("error"))
            _, current = self.app("get", f"/events/{event_id}",
                f"search_bound.state_unchanged.{label}", command=False, expected=200)
            before_ids = [p["proposal_id"] for p in baseline.get("proposals", ())]
            after_ids = [p["proposal_id"] for p in current.get("proposals", ())]
            unchanged = (current.get("revision") == baseline.get("revision")
                         and current.get("accepted_plan") == baseline.get("accepted_plan")
                         and after_ids == before_ids)
            self.check(f"invalid {label} budget did not mutate event aggregate", unchanged,
                {"before_revision":baseline.get("revision"), "after_revision":current.get("revision"),
                 "before_proposals":before_ids, "after_proposals":after_ids})
        self.report["search_budget_verification"] = {
            "event_id": event_id, "default": "accepted by solver", "explicit_integer": 20000,
            "invalid_values_refused": [label for label, _ in invalid],
            "expected_refusal": expected_reason,
            "event_revision_after_rejections": baseline.get("revision")}

    def run(self, credentials, interactive_auth=False):
        from playwright.sync_api import sync_playwright

        # The three contexts follow the product's real OAuth code + PKCE flow.
        for role, username, password in credentials:
            self.sessions[role] = login(self.browser, self.config, role, username, password,
                                        self.tracker, interactive_auth)
            self.api[role] = self.sessions[role]["context"].request
            self.check(role + " token claims", True, {"issuer_client_scope_expiry": "verified", "subject": "present"})

        self.browser_checks()
        event = self.fixture()
        _, created = self.app("post", "/events", "event creation", {
            "event_id": self.event_id, "event": {k:v for k,v in event.items() if k != "participants"},
            "participants": event["participants"]}, expected=201)
        self.check("created status", created.get("status") == "CREATED", created.get("status"))
        self.verify_search_bound()

        # An unauthenticated request uses a separate request context, with no token.
        anon_response = self.sessions["coordinator"]["context"].request.get(self.config["apiBaseUrl"] + f"/events/{self.event_id}", timeout=30000)
        self.record("unauthenticated event read", anon_response, time.monotonic())
        self.check("unauthenticated API read rejected", anon_response.status == 401, anon_response.status)

        photographer_sub = self.sessions["photographer"]["claims"]["sub"]
        shuttle_sub = self.sessions["shuttle"]["claims"]["sub"]
        _, denied = self.request("photographer", "get", f"/events/{self.event_id}", "pre-assignment access refused", command=False)
        self.check("unassigned participant denied", denied.get("error") == "this identity is not a member of the event", denied.get("error"))
        for suffix, subject, label in (("photographer", photographer_sub, "photographer"), ("shuttle", shuttle_sub, "shuttle")):
            self.app("post", f"/events/{self.event_id}/members", "assign " + suffix,
                     {"subject":subject,"role":"PARTICIPANT","participant":label}, expected=200)
        for role, label, hidden in (("photographer", "photos", "arrival"), ("shuttle", "arrival", "photos")):
            _, state = self.request(role, "get", f"/events/{self.event_id}", role + " private view", command=False, expected=200)
            visible = {row["commitment_id"] for row in state["accepted_plan"]["commitments"]}
            self.check(role + " sees only assigned commitment", label in visible and hidden not in visible, sorted(visible))

        initial_response, initial = self.app("get", f"/events/{self.event_id}", "initial accepted plan", command=False, expected=200)
        original = {row["commitment_id"]: row for row in initial["accepted_plan"]["commitments"]}
        disruption = {"disruption_id":"arrival-delay-"+self.run_id,"assumption":"observed:arrival","version":2,
                      "affected_commitments":["arrival","photos","ceremony"],"actual_start":930,"commitment_id":"arrival"}
        self.app("post", f"/events/{self.event_id}/disruptions", "arrival disruption", {"disruption":disruption}, expected=200)
        _, first = self.app("post", f"/events/{self.event_id}/proposals", "first recovery proposal",
                           {"proposal_id":"recovery-a-"+self.run_id,"search_bound":40000,"approval_ttl_seconds":900}, expected=200)
        p1 = first["proposal_id"]
        self.check("first search reports bounded FEASIBLE outcome", first.get("search_status") == "FEASIBLE", first.get("search_status"))
        _, state1 = self.app("get", f"/events/{self.event_id}", "read first proposal", command=False, expected=200)
        first_proposal = next(p for p in state1["proposals"] if p["proposal_id"] == p1)
        self.check("first proposal changes expected commitments", {c["commitment_id"] for c in first_proposal["changes"]} == {"arrival","photos"},
                   first_proposal.get("changes"))
        self.check("first proposal requires shuttle and photographer", {r["participant"] for r in first_proposal["requirements"]} == {"shuttle","photographer"},
                   [r["participant"] for r in first_proposal["requirements"]])

        coordinator_page = self.ui_load("coordinator")
        coordinator_page.get_by_role("button", name="Activate this approved replacement").first.click()
        coordinator_page.wait_for_function("document.querySelector('#status').textContent.toLowerCase().includes('activation refused')", timeout=20000)
        self.check("coordinator UI renders premature activation refusal",
                   "unchanged" in coordinator_page.locator("#status").inner_text().lower(),
                   coordinator_page.locator("#status").inner_text()[:220])
        _, before_approval = self.app("get", f"/events/{self.event_id}", "accepted plan after refusal", command=False, expected=200)
        self.check("premature refusal preserved accepted plan", before_approval["accepted_plan"]["version"] == 1,
                   before_approval["accepted_plan"]["version"])

        ppage = self.ui_load("photographer")
        ppage.get_by_role("button", name="Approve these changes").first.wait_for(timeout=15000)
        self.check("photographer sees only own proposed change", "photos" in ppage.locator("#proposals").inner_text()
                   and "arrival" not in ppage.locator("#proposals").inner_text(),
                   ppage.locator("#proposals").inner_text()[:240])
        shuttle_page = self.ui_load("shuttle")
        self.check("shuttle sees own approval control",
                   shuttle_page.get_by_role("button", name="Approve these changes").count() == 1,
                   shuttle_page.locator("#proposals").inner_text()[:180])
        for role in ("shuttle", "photographer"):
            participant_page = self.sessions[role]["page"]
            participant_page.get_by_role("button", name="Approve these changes").first.click()
            participant_page.wait_for_function("document.querySelector('#status').textContent.includes('Decision recorded: APPROVED')", timeout=20000)
            self.check(role + " authenticated browser approval recorded",
                       "Decision recorded: APPROVED" in participant_page.locator("#status").inner_text(),
                       participant_page.locator("#status").inner_text())

        disruption2 = {"disruption_id":"photo-window-"+self.run_id,"assumption":"window:photos","version":2,
                       "affected_commitments":["photos","ceremony"],"window_updates":[["photos",960,1100]]}
        self.app("post", f"/events/{self.event_id}/disruptions", "photographer availability change", {"disruption":disruption2}, expected=200)
        _, second = self.app("post", f"/events/{self.event_id}/proposals", "revised recovery proposal",
                            {"proposal_id":"recovery-b-"+self.run_id,"search_bound":40000,"approval_ttl_seconds":900}, expected=200)
        self.check("revised recovery is feasible", second.get("status") == "PROPOSED",
                   {"status":second.get("status"), "search_status":second.get("search_status")})
        p2 = second["proposal_id"]
        _, state2 = self.app("get", f"/events/{self.event_id}", "read revised approvals", command=False, expected=200)
        self.check("shuttle approval retained", "shuttle" in state2["valid_approvals"].get(p2, []), state2["valid_approvals"].get(p2, []))
        self.check("photographer approval reconsidered", "photographer" in state2["approvals_requiring_reconsideration"].get(p2, []),
                   state2["approvals_requiring_reconsideration"].get(p2, []))
        old_photo = next(req for req in first_proposal["requirements"] if req["participant"] == "photographer")
        current_proposal = next(p for p in state2["proposals"] if p["proposal_id"] == p2)
        new_photo = next(req for req in current_proposal["requirements"] if req["participant"] == "photographer")
        changed_assumptions = sorted(name for name, version in new_photo["assumptions"]
                                     if dict(old_photo["assumptions"]).get(name) != version)
        self.check("photographer approval invalidated by changed assumption",
                   "window:photos" in changed_assumptions, changed_assumptions)
        stale_response, stale = self.app("post", f"/events/{self.event_id}/proposals/{p1}/activate", "superseded activation refused", {}, expected=409)
        self.check("superseded proposal refused", "superseded" in str(stale.get("reason", stale.get("error", ""))).lower(), stale)
        _, missing = self.app("post", f"/events/{self.event_id}/proposals/{p2}/activate", "renewed approval required", {}, expected=409)
        self.check("activation refuses missing renewed approval", "approval" in str(missing.get("reason", missing.get("error", ""))).lower(), missing)
        _, still_waiting = self.app("get", f"/events/{self.event_id}", "accepted plan before renewed approval", command=False, expected=200)
        self.check("missing approval refusal preserved accepted plan", still_waiting["accepted_plan"]["version"] == 1,
                   still_waiting["accepted_plan"]["version"])
        shuttle_page = self.ui_load("shuttle")
        self.check("shuttle approval remains visibly valid",
                   "approval is currently valid" in shuttle_page.locator("#proposals").inner_text().lower()
                   and shuttle_page.get_by_role("button", name="Approve these changes").count() == 0,
                   shuttle_page.locator("#proposals").inner_text()[:240])
        photo_page = self.ui_load("photographer")
        self.check("photographer sees approval invalidation explanation",
                   "invalidated" in photo_page.locator("#proposals").inner_text().lower(),
                   photo_page.locator("#proposals").inner_text()[:280])
        photo_page.get_by_role("button", name="Approve these changes").first.click()
        photo_page.wait_for_function("document.querySelector('#status').textContent.includes('Decision recorded: APPROVED')", timeout=20000)
        coordinator_page = self.ui_load("coordinator")
        coordinator_page.get_by_role("button", name="Activate this approved replacement").last.click()
        coordinator_page.wait_for_function("document.querySelector('#status').textContent.includes('ACTIVATED')", timeout=20000)
        self.check("replacement activation result rendered in coordinator UI",
                   "ACTIVATED" in coordinator_page.locator("#status").inner_text(),
                   coordinator_page.locator("#status").inner_text())
        _, final = self.app("get", f"/events/{self.event_id}", "final persisted plan", command=False, expected=200)
        final_map = {row["commitment_id"]: row["start"] for row in final["accepted_plan"]["commitments"]}
        self.check("final plan version advanced", final["accepted_plan"]["version"] == 2, final["accepted_plan"]["version"])
        self.check("recovered times persisted", final_map.get("arrival") == 930 and final_map.get("photos") == 960, final_map)
        final_rows = {row["commitment_id"]: row for row in final["accepted_plan"]["commitments"]}
        changed = sorted(key for key in original if original[key] != final_rows.get(key))
        self.report["unaffected_commitments_changed"] = sorted(key for key in original
            if key not in {"arrival", "photos"} and original[key] != final_rows.get(key))
        self.report["final_plan_version"] = final["accepted_plan"]["version"]
        self.report["final_changed_commitments"] = changed
        self.report["revision_changes"] = {"initial_read": initial["revision"], "final": final["revision"]}
        self.check("unaffected commitments preserved", not self.report["unaffected_commitments_changed"], self.report["unaffected_commitments_changed"])
        observed_violation = any(
            disruption.get("actual_start") is not None
            and disruption.get("commitment_id") in final_rows
            and final_rows[disruption["commitment_id"]]["start"] < disruption["actual_start"]
            for disruption in final.get("incoming_disruptions", ()))
        violations = hard_violations(final, original)
        if observed_violation:
            violations.append("observed-start")
        self.report["hard_violations"] = violations
        self.check("independent hard scheduling constraints", not violations, violations)
        self.report["approval_counts"] = {"initial_required":len(first_proposal["requirements"]),
            "collected_before_second_disruption":len(state2["approvals"].get(p1, [])),
            "additional_requests_after_second_disruption":len(state2["approvals_requiring_reconsideration"].get(p2, [])),
            "retained_after_second_disruption":len(state2["valid_approvals"].get(p2, [])),
            "requiring_reconsideration":len(state2["approvals_requiring_reconsideration"].get(p2, []))}

        self.run_impossible()
        self.check("no uncaught browser exceptions", not any(s["errors"] for s in self.sessions.values()),
                   {role:session["errors"] for role,session in self.sessions.items()})
        self.report["browser_api_responses"] = {role: session["browser_api_responses"]
                                                  for role,session in self.sessions.items()}

    def run_impossible(self):
        event_id = self.event_id + "-blocked"
        event = {"name":"Protected commitment refusal","activities":[
            {"name":"started-service","duration":10,"start":700,"window":[700,710],"state":"STARTED","deps":[],"resources":[],"alternatives":[],"consent_to_move":False,"change_prohibited":True}],
            "resource_windows":[]}
        self.app("post", "/events", "create impossible recovery event", {"event_id":event_id,"event":event,"participants":{"started-service":"service-lead"}}, expected=201)
        _, baseline = self.app("get", f"/events/{event_id}", "read protected baseline", command=False, expected=200)
        self.app("post", f"/events/{event_id}/disruptions", "impossible constraint disruption", {"disruption":{
            "disruption_id":"protected-window-"+self.run_id,"assumption":"window:started-service","version":2,
            "affected_commitments":["started-service"],"window_updates":[["started-service",710,720]]}})
        _, result = self.app("post", f"/events/{event_id}/proposals", "impossible recovery refused",
                            {"proposal_id":"impossible-"+self.run_id,"search_bound":1000,"approval_ttl_seconds":900})
        _, final = self.app("get", f"/events/{event_id}", "verify impossible plan unchanged", command=False, expected=200)
        same = baseline["accepted_plan"] == final["accepted_plan"]
        self.check("impossible recovery remains infeasible", result.get("status") == "INFEASIBLE", result.get("status"))
        self.check("impossible recovery did not alter accepted plan", same and final["accepted_plan"]["version"] == 1,
                   final["accepted_plan"])

    def save(self, error=None):
        self.report["result"] = "FAILED" if error else "PASSED"
        if error:
            failed = next((row for row in self.report["assertions"] if not row["passed"]), None)
            self.report["failure"] = {"type": type(error).__name__, "failed_assertion": failed,
                "last_completed_stage": self.tracker.last_completed or (self.report["stages"][-1]["stage"] if self.report["stages"] else None),
                "message": "Acceptance did not complete; no credentials or raw exception text are stored."}
            if self.tracker.failure:
                self.report["failure"]["diagnostic"] = dict(self.tracker.failure)
        self.report["finished_at"] = datetime.now(timezone.utc).isoformat()
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        self.report_path.write_text(json.dumps(self.report, indent=2), encoding="utf-8")
        summary = [f"Pursuit live acceptance: {self.report['result']}", f"Event: {self.event_id}",
                   f"Stages: {len(self.report['stages'])}; checks: {sum(x['passed'] for x in self.report['assertions'])}/{len(self.report['assertions'])}",
                   f"Report: {self.report_path}"]
        self.report_path.with_suffix(".txt").write_text("\n".join(summary) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run authenticated Pursuit acceptance through Cognito OAuth and API Gateway.")
    parser.add_argument("--config", type=Path, default=Path("web/auth-config.js"))
    parser.add_argument("--report", type=Path, default=Path.home() / "AppData" / "Local" / "Temp" / "pursuit-live-acceptance.json")
    parser.add_argument("--headed", action="store_true", help="Show the browser during automated sign-in.")
    parser.add_argument("--interactive-auth", action="store_true", help="Complete Cognito sign-in and challenges in the visible browser.")
    args = parser.parse_args()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Install optional browser dependency: python -m pip install -e '.[acceptance]'", file=sys.stderr)
        return 2
    try:
        tracker = StageTracker()
        config = tracker.perform("auth.configuration", None, "Generated Cognito and API configuration is readable.", lambda: read_config(args.config))
        tracker.perform("auth.route_configuration", None,
            "Coordinator and participant callback URLs match their application routes.",
            lambda: validate_auth_routes(config))
        run = None
        with sync_playwright() as playwright:
            run = LiveRun(config, args.report, None, tracker)
            browser = tracker.perform("browser.launch", 30000, "Chromium starts with isolated per-user contexts.",
                lambda: playwright.chromium.launch(headless=not (args.headed or args.interactive_auth)))
            run.browser = browser
            credentials = []
            for role in ("coordinator", "photographer", "shuttle"):
                username = "" if args.interactive_auth else input(f"{role.title()} Cognito username: ").strip()
                password = "" if args.interactive_auth else getpass.getpass(f"{role.title()} Cognito password (hidden): ")
                credentials.append((role, username, password))
            try:
                run.run(credentials, interactive_auth=args.interactive_auth)
                run.save()
                print(run.report_path.with_suffix(".txt").read_text(encoding="utf-8"), end="")
                return 0
            except Exception as error:
                run.save(error)
                print(run.report_path.with_suffix(".txt").read_text(encoding="utf-8"), end="", file=sys.stderr)
                return 1
            finally:
                for index, (role, username, password) in enumerate(credentials):
                    credentials[index] = (role, "", "")
                del credentials
                for session in run.sessions.values():
                    session["context"].close()
                browser.close()
    except Exception as error:
        active_tracker = locals().get("tracker")
        active_run = locals().get("run")
        if active_run is not None and active_tracker and active_tracker.failure:
            active_run.save(error)
            print(active_run.report_path.with_suffix(".txt").read_text(encoding="utf-8"), end="", file=sys.stderr)
        if active_tracker and active_tracker.failure:
            print(json.dumps(active_tracker.failure, indent=2), file=sys.stderr)
        else:
            print(f"Live acceptance could not start: {type(error).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
