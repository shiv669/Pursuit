"""Local visual regression using persisted synthetic engine evidence only."""
import json
import os
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
OUT = Path(os.environ.get("TEMP", "/tmp")) / "pursuit-product-after"
EVIDENCE = json.loads((WEB / "judge-evidence.json").read_text(encoding="utf-8"))
STATES = {step["action"]: step["state"] for step in EVIDENCE["steps"]}
AUTH = {
    "apiBaseUrl": "https://pursuit.visual.test", "cognitoDomain": "https://cognito.visual.test",
    "clientId": "visual-only", "userPoolId": "visual-only",
    "issuer": "https://cognito.visual.test/ap-southeast-2_visual",
    "redirectUris": {"coordinator": "https://app.visual.test/coordinator.html", "participant": "https://app.visual.test/participant.html"},
    "logoutUris": {"coordinator": "https://app.visual.test/coordinator.html", "participant": "https://app.visual.test/participant.html"},
}


def participant_state(source, label):
    state = json.loads(json.dumps(source))
    names = {name for name, owner in state["participants"].items() if owner == label}
    state["event"]["activities"] = [row for row in state["event"]["activities"] if row["name"] in names]
    state["accepted_plan"]["commitments"] = [row for row in state["accepted_plan"]["commitments"] if row["commitment_id"] in names]
    state["blocked_commitments"] = [name for name in state["blocked_commitments"] if name in names]
    state["incoming_disruptions"] = [
        {**row, "affected_commitments": [name for name in row.get("affected_commitments", []) if name in names]}
        for row in state["incoming_disruptions"] if names.intersection(row.get("affected_commitments", []))
    ]
    state["proposals"] = [
        {**proposal,
         "changes": [row for row in proposal.get("changes", []) if row.get("participant") == label],
         "requirements": [row for row in proposal.get("requirements", []) if row.get("participant") == label],
         "replacement": {**proposal["replacement"], "commitments": [row for row in proposal["replacement"].get("commitments", []) if row.get("participant") == label]}}
        for proposal in state["proposals"] if any(row.get("participant") == label for row in proposal.get("requirements", []))
    ]
    for field in ("approvals", "valid_approvals", "approvals_requiring_reconsideration"):
        state[field] = {key: [name for name in values if name == label] for key, values in state[field].items() if any(p["proposal_id"] == key for p in state["proposals"])}
    return state


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(WEB)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    issues = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            for width, height in ((360, 800), (390, 844), (768, 1024), (1440, 1000)):
                for role, action, identity in (
                    ("coordinator", "propose_second", "coordinator"),
                    ("coordinator", "activate_current", "coordinator"),
                    ("participant", "propose_second", "photographer"),
                    ("participant", "propose_second", "shuttle"),
                    ("participant", "activate_current", "photographer"),
                ):
                    state = STATES[action] if role == "coordinator" else participant_state(STATES[action], identity)
                    context = browser.new_context(viewport={"width": width, "height": height})
                    page = context.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.route("**/auth-config.js", lambda route: route.fulfill(status=200, content_type="application/javascript", body="window.PURSUIT_AUTH_CONFIG=" + json.dumps(AUTH) + ";"))
                    page.route("https://cognito.visual.test/oauth2/token", lambda route: route.fulfill(status=200, content_type="application/json", headers={"access-control-allow-origin": base, "access-control-allow-headers": "content-type", "access-control-allow-methods": "POST, OPTIONS"}, body='{"access_token":"visual-only","expires_in":3600}'))
                    page.route("https://pursuit.visual.test/events/**", lambda route, request, data=state: route.fulfill(status=200, content_type="application/json", headers={"access-control-allow-origin": base, "access-control-allow-headers": "authorization,content-type,idempotency-key", "access-control-allow-methods": "GET,POST,OPTIONS"}, body=json.dumps(data)))
                    page.add_init_script("""if(location.pathname.includes('coordinator')){sessionStorage.setItem('pursuit.coord.state','visual');sessionStorage.setItem('pursuit.coord.verifier','visual');sessionStorage.setItem('pursuit.coord.event','visual-event')}else{sessionStorage.setItem('pursuit.pkce.state','visual');sessionStorage.setItem('pursuit.pkce.verifier','visual');}""")
                    suffix = "&event=visual-event#invite=visual-token" if role == "participant" else ""
                    page.goto(f"{base}/{role}.html?code=local&state=visual{suffix}", wait_until="networkidle")
                    page.wait_for_timeout(80)
                    page_errors = errors[:]
                    metrics = page.evaluate("() => ({width:innerWidth,scrollWidth:document.documentElement.scrollWidth,bodyFont:getComputedStyle(document.body).fontFamily,bg:getComputedStyle(document.body).backgroundColor,conversation:document.querySelector('.conversation,.participant-feed')?.getBoundingClientRect().toJSON(),outgoing:[...document.querySelectorAll('.chat-message.user')].map(x=>getComputedStyle(x).alignSelf)})")
                    checks = [
                        (not page_errors, f"uncaught browser error {page_errors}"),
                        (metrics["scrollWidth"] <= width + 1, f"horizontal overflow at {width}: {metrics}"),
                        ("inter" in metrics["bodyFont"].lower(), f"font fallback unexpected: {metrics['bodyFont']}"),
                        (page.locator(".brand").inner_text() == "Pursuit", "brand rendering duplicated"),
                        (page.locator("#signup").count() == 1 and page.locator("#signup").evaluate("e=>e.hidden"), "signup remains visible after authentication"),
                    ]
                    if role == "coordinator" and action == "propose_second":
                        text = page.locator("#conversation").inner_text()
                        checks += [
                            ("earlier approval retained" in text.lower(), "retained approval missing"),
                            ("needs to confirm again" in text.lower(), "invalidated approval missing"),
                            ("Use this revised plan" not in text, "activation shown before required approval"),
                        ]
                    if role == "coordinator" and action == "activate_current":
                        text = page.locator("#conversation").inner_text()
                        checks += [
                            ("Recovery is active" in text, "active plan state not rendered"),
                            ("approval renewed after" in text.lower(), "renewed decision not distinguished"),
                            ("earlier approval retained" in text.lower(), "retained decision not distinguished"),
                            ("0 of 2" not in text, "current-valid count confused with historical decisions"),
                        ]
                    if role == "participant" and action == "propose_second":
                        text = page.locator("#proposals").inner_text()
                        checks += [
                            (page.get_by_role("button", name="Approve this change").count() == (1 if identity == "photographer" else 0), "participant approval action does not match this participant's state"),
                            (("Photos" not in text if identity == "shuttle" else True), "cross-participant commitment shown"),
                        ]
                    if role == "participant" and action == "activate_current":
                        text = page.locator("#accepted").inner_text()
                        checks += [
                            ("Changed event conditions affect" not in text, "resolved disruption still presented as needing review"),
                            (page.get_by_role("button", name="Approve this change").count() == 0, "decision action remained after activation"),
                        ]
                    for ok, why in checks:
                        if not ok:
                            issues.append(f"{role}/{identity}/{action}/{width}: {why}")
                    if width in (360, 390, 1440) and action in ("propose_second", "activate_current"):
                        page.screenshot(path=str(OUT / f"{role}-{identity}-{action}-{width}.png"), full_page=False)
                    context.close()
            context = browser.new_context(viewport={"width": 360, "height": 800})
            page = context.new_page()
            page.route("**/auth-config.js", lambda route: route.fulfill(status=200, content_type="application/javascript", body="window.PURSUIT_AUTH_CONFIG=" + json.dumps(AUTH) + ";"))
            page.route("https://cognito.visual.test/oauth2/token", lambda route: route.fulfill(status=200, content_type="application/json", headers={"access-control-allow-origin": base, "access-control-allow-headers": "content-type", "access-control-allow-methods": "POST, OPTIONS"}, body='{"access_token":"visual-only","expires_in":3600}'))
            page.add_init_script("sessionStorage.setItem('pursuit.coord.state','visual');sessionStorage.setItem('pursuit.coord.verifier','visual');")
            page.goto(f"{base}/coordinator.html?code=local&state=visual", wait_until="networkidle")
            page.locator("#setupText").fill("Winter wedding")
            page.locator("#setupReply button[type=submit]").click()
            outgoing_alignment=page.locator(".setup-messages .chat-message.user").first.evaluate("e=>{const b=e.getBoundingClientRect(),p=e.parentElement.getBoundingClientRect();return {rightGap:Math.abs(p.right-b.right),startsOnRight:b.left>p.left+p.width/2}}")
            page.locator("#setupText").fill("Photography with Maya at 3 PM for 60 minutes")
            page.locator("#setupReply button[type=submit]").click()
            page.locator("#setupText").fill("2 PM to 5 PM")
            page.locator("#setupReply button[type=submit]").click()
            page.get_by_role("button", name="No dependency").click()
            page.get_by_role("button", name="No shared resource").click()
            page.get_by_role("button", name="Add a commitment").click()
            page.locator("#setupText").fill("Ceremony with Alex at 5 PM for 30 minutes")
            page.locator("#setupReply button[type=submit]").click()
            page.locator("#setupText").fill("fixed")
            page.locator("#setupReply button[type=submit]").click()
            page.locator("#setupText").fill("Photography")
            page.locator("#setupReply button[type=submit]").click()
            page.get_by_role("button", name="No shared resource").click()
            page.get_by_role("button", name="Review event").click()
            page.get_by_role("button", name="Edit commitment").first.click()
            page.get_by_label("Commitment name").fill("Portraits")
            page.get_by_label("Start time").fill("15:20")
            page.get_by_role("button", name="Save this change").click()
            review = page.locator("#setupReview").inner_text()
            if "Portraits" not in review or "After Portraits" not in review or "Create this event" not in review:
                issues.append("coordinator onboarding: editable review did not update the renamed activity and dependency")
            if outgoing_alignment["rightGap"] > 1 or not outgoing_alignment["startsOnRight"]:
                issues.append(f"coordinator onboarding: outgoing message is not right aligned; actual={outgoing_alignment}")
            if page.evaluate("document.documentElement.scrollWidth > innerWidth"):
                issues.append("coordinator onboarding: horizontal overflow at 360px")
            page.screenshot(path=str(OUT / "coordinator-onboarding-review-360.png"), full_page=False)
            context.close()
            browser.close()
    finally:
        server.shutdown()
    if issues:
        raise AssertionError("\n".join(issues))
    print(f"local browser presentation fixtures: PASS (4 viewports; synthetic recorded state; screenshots {OUT})")


if __name__ == "__main__":
    main()
