"""Run Playwright against the exact static deployment archive."""
import argparse
import json
from functools import partial
import http.server
from pathlib import Path
import tempfile
import threading
import zipfile

from playwright.sync_api import sync_playwright


def verify(archive: Path, port: int, output: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="pursuit-static-review-") as temporary:
        root = Path(temporary)
        with zipfile.ZipFile(archive) as package:
            package.extractall(root)
        handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        output.mkdir(parents=True, exist_ok=True)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                failures = []
                api_calls = []
                benchmark_failures = []
                try:
                    for width, height in ((1440,900),(1024,800),(768,1024),(430,932),(390,844),(360,800)):
                        page = browser.new_page(viewport={"width":width,"height":height}, device_scale_factor=1)
                        page.on("pageerror", lambda error: failures.append(str(error)))
                        page.on("requestfailed", lambda request: failures.append(f"request failed: {request.url}"))
                        page.on("request", lambda request: api_calls.append(request.url) if "/api/" in request.url else None)
                        response = page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                        assert response and response.status == 200, f"root HTTP failed at {width}"
                        page.wait_for_selector("#welcome-title")
                        assert "same page" in page.locator("#welcome-title").inner_text().lower()
                        assert page.locator(".entry-link").count() == 2
                        assert page.get_by_role("link", name="See a recorded recovery").is_visible()
                        assert page.evaluate("[...document.styleSheets].some(sheet => { try { return sheet.cssRules.length > 0; } catch { return false; } })"), f"homepage stylesheet did not load at {width}"
                        assert page.evaluate("getComputedStyle(document.body).fontFamily.toLowerCase().includes('inter')"), f"homepage typography missing at {width}"
                        overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1")
                        assert not overflow, f"public root horizontal overflow at {width}"
                        nav_boxes = page.locator(".site-head nav a").evaluate_all("nodes => nodes.map(n => {const r=n.getBoundingClientRect(); return [r.left,r.top,r.right,r.bottom]})")
                        for i, first in enumerate(nav_boxes):
                            for second in nav_boxes[i+1:]:
                                overlaps = first[0] < second[2] and first[2] > second[0] and first[1] < second[3] and first[3] > second[1]
                                assert not overlaps, f"navigation links overlap at {width}"
                        if width in (1440,390):
                            page.screenshot(path=str(output / f"home-{width}.png"), full_page=True)
                        demo = page.goto(f"http://127.0.0.1:{port}/recorded-demo.html", wait_until="networkidle")
                        assert demo and demo.status == 200
                        page.wait_for_selector("#journey button")
                        page.wait_for_function("document.querySelector('#recordingStatus')?.textContent.includes('Recorded engine output')")
                        recorded = page.evaluate("fetch('/judge-evidence.json').then(response => response.json())")
                        assert page.evaluate("[...document.styleSheets].some(sheet => { try { return sheet.cssRules.length > 0; } catch { return false; } })"), f"recorded stylesheet did not load at {width}"
                        assert not page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"), f"recorded page overflow at {width}"
                        page.locator("#next").click()
                        assert page.locator("#stepCounter").inner_text().startswith("Recorded moment 2 of")
                        page.locator("#previous").click()
                        page.locator("#journey button").filter(has_text="First recovery").click()
                        assert page.locator("#stepOutcome").get_attribute("data-status") == "PROPOSED"
                        page.locator("#journey button").filter(has_text="Superseded proposal refused").click()
                        stale = next(row for row in recorded["steps"] if row["action"] == "activate_old")
                        assert page.locator("#stepOutcome").get_attribute("data-status") == stale["outcome"]["status"]
                        page.locator("#journey button").filter(has_text="Premature activation refused").click()
                        refused = next(row for row in recorded["steps"] if row["action"] == "activate_current" and row["outcome"].get("status") == "REJECTED")
                        assert page.locator("#stepOutcome").get_attribute("data-status") == refused["outcome"]["status"]
                        page.locator("#journey button").filter(has_text="Photographer renews approval").click()
                        renewed = next(row for row in recorded["steps"] if row["action"] == "approve" and row["participant"] == "photographer" and any(p["generation"] > 1 for p in row["state"]["proposals"]))
                        assert page.locator("#stepOutcome").get_attribute("data-status") == renewed["outcome"]["status"]
                        page.locator("#journey button").filter(has_text="Revised recovery").click()
                        assert "FEASIBLE" in page.locator("#stepOutcome").inner_text()
                        revised = next(i for i,row in enumerate(recorded["steps"]) if row["action"] == "propose_second")
                        expected_approvals = page.evaluate("args => window.PursuitJudgeState.buildPresentation(args.state, args.steps.map(step => ({step:step.action,outcome:step.outcome}))).approvals.map(item => ({participant:item.participant,status:item.status}))", {"state":recorded["steps"][revised]["state"],"steps":recorded["steps"][:revised+1]})
                        actual_approvals = page.locator("#recordedApprovals .approval-row").evaluate_all("rows => rows.map(row => ({participant:row.dataset.participant,status:row.dataset.approvalStatus}))")
                        assert actual_approvals == expected_approvals, f"revised approval states differ; expected={expected_approvals!r}, actual={actual_approvals!r}"
                        page.locator("#journey button").filter(has_text="Replacement activated").click()
                        assert "ACTIVATED" in page.locator("#stepOutcome").inner_text()
                        statuses = page.locator("#recordedApprovals").inner_text()
                        assert "Approved · retained" in statuses and "Approved · renewed" in statuses
                        assert "SUPERSEDED" in page.locator("#proposalHistory").inner_text()
                        page.locator("#next").click()
                        assert "INFEASIBLE" in page.locator("#stepOutcome").inner_text()
                        page.locator("#restart").click()
                        assert page.locator("#stepCounter").inner_text().startswith("Recorded moment 1 of")
                        labels = {"whole":"Whole-plan approval", "commitment":"Commitment-content approval", "participant":"Pursuit dependency-scoped approval"}
                        displayed = page.locator("#policyResults .comparison-row").evaluate_all("rows => Object.fromEntries(rows.map(row => [row.dataset.policy, Object.fromEntries(Array.from(row.querySelectorAll('[data-field]')).map(cell => [cell.dataset.field, {value:cell.dataset.value, text:cell.textContent.trim()}]))]))")
                        if set(displayed) != set(labels):
                            benchmark_failures.append({"viewport":width,"case":"policy rows","expected":sorted(labels),"actual":sorted(displayed)})
                        for policy, label in labels.items():
                            result = recorded["comparison"][policy]
                            expected_fields = {"initial_requests":result["initial_requests"], "additional_requests":result["additional_requests"], "retained":result["retained"], "invalid_retained_approvals":result["invalid_retained_approvals"], "hard_constraint_violations":result["hard_constraint_violations"], "activation":result["activation"]}
                            actual_fields = displayed.get(policy)
                            actual_values = {key:entry["value"] for key,entry in actual_fields.items()} if actual_fields else None
                            expected_values = {key:str(value) for key,value in expected_fields.items()}
                            if actual_values != expected_values:
                                benchmark_failures.append({"viewport":width,"case":f"policy:{policy}","expected":expected_values,"actual":actual_values})
                            visible_labels = {"initial_requests":"Initial", "additional_requests":"Additional", "retained":"Retained", "invalid_retained_approvals":"Stale kept", "hard_constraint_violations":"Violations", "activation":""}
                            actual_text = {key:entry["text"] for key,entry in actual_fields.items()} if actual_fields else None
                            expected_text = {key:(f"{visible_labels[key]} {value}".strip()) for key,value in expected_values.items()}
                            if actual_text != expected_text:
                                benchmark_failures.append({"viewport":width,"case":f"visible-policy:{policy}","expected":expected_text,"actual":actual_text})
                        displayed_sweep = page.locator("#sweepResults .sweep-case").evaluate_all("rows => Object.fromEntries(rows.map(row => [row.dataset.affected, Object.fromEntries(Array.from(row.querySelectorAll('[data-policy]')).map(cell => [cell.dataset.policy, {value:cell.dataset.value, text:cell.textContent.trim()}]))]))")
                        if set(displayed_sweep) != set(recorded["affected_participant_sweep"]):
                            benchmark_failures.append({"viewport":width,"case":"sweep rows","expected":sorted(recorded["affected_participant_sweep"]),"actual":sorted(displayed_sweep)})
                        for affected, scenario in recorded["affected_participant_sweep"].items():
                            expected_values = {policy:str(scenario[policy]["additional_approval_requests"]) for policy in ("whole", "commitment", "participant")}
                            actual_case = displayed_sweep.get(affected)
                            actual_values = {policy:entry["value"] for policy,entry in actual_case.items()} if actual_case else None
                            if actual_values != expected_values:
                                benchmark_failures.append({"viewport":width,"case":f"sweep:{affected}","expected":expected_values,"actual":actual_values})
                            visible_names = {"whole":"whole plan", "commitment":"content-only", "participant":"dependency-scoped"}
                            actual_text = {policy:entry["text"] for policy,entry in actual_case.items()} if actual_case else None
                            expected_text = {policy:f"{visible_names[policy]} {value} additional" for policy,value in expected_values.items()}
                            if actual_text != expected_text:
                                benchmark_failures.append({"viewport":width,"case":f"visible-sweep:{affected}","expected":expected_text,"actual":actual_text})
                        whole = recorded["comparison"]["whole"]["additional_requests"]
                        pursuit = recorded["comparison"]["participant"]["additional_requests"]
                        reduction = round((whole - pursuit) / whole * 100) if whole else None
                        if reduction is None:
                            assert "No request reduction" in page.locator("#requestReduction").inner_text()
                        else:
                            assert f"{reduction}%" in page.locator("#requestReduction").inner_text()
                        if width in (1440,390):
                            page.screenshot(path=str(output / f"recorded-{width}.png"), full_page=True)
                        for route in ("/coordinator.html","/participant.html"):
                            result = page.goto(f"http://127.0.0.1:{port}{route}", wait_until="networkidle")
                            assert result and result.status == 200, f"{route} failed at {width}"
                            assert page.locator("#login").count() == 1
                            assert page.locator("#login").is_visible()
                            assert page.locator("#signup").is_visible(), f"Cognito signup entry missing at {route}"
                            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), f"{route} overflow at {width}"
                            assert page.locator("#eventId").is_hidden(), f"technical event code escaped advanced settings at {route}"
                            event_details=page.locator("#eventId").locator("xpath=ancestor::details")
                            event_details.locator("summary").click()
                            input_box = page.locator("#eventId").bounding_box()
                            label_box = page.locator("#eventId").locator("xpath=ancestor::label").bounding_box()
                            assert input_box and label_box and input_box["y"] > label_box["y"], f"event label overlaps its input at {route}/{width}"
                            event_details.locator("summary").click()
                            composer = "#coordinatorMessage" if route == "/coordinator.html" else "#participantMessage"
                            assert page.locator(composer).is_hidden(), f"unauthenticated composer visible at {route}"
                            assert page.locator(".coord-chat, .participant-chat").count() == 1, f"conversation surface missing at {route}"
                            if route == "/coordinator.html":
                                assert page.locator(".chat-next").is_hidden(), "initial state shows a redundant next-step prompt before an event is open"
                                assert page.locator("#eventSetup").is_hidden(), "event setup was exposed before authentication"
                                assert page.evaluate("Boolean(window.PursuitEventSetup?.createEventSetup)"), "conversational event builder failed to load"
                            assert page.evaluate("[...document.styleSheets].some(sheet => { try { return sheet.href?.endsWith('/css/chat.css') && sheet.cssRules.length > 0; } catch { return false; } })"), f"chat stylesheet did not load at {route}"
                            if width in (1440,390):
                                page.screenshot(path=str(output / f"{route.strip('/').replace('.html','')}-{width}.png"), full_page=True)
                        page.close()
                finally:
                    browser.close()
                if benchmark_failures:
                    failures.append("benchmark evidence/render mismatch: " + json.dumps(benchmark_failures, sort_keys=True))
                if api_calls:
                    failures.append("public static pages requested local APIs: " + json.dumps(api_calls))
                if failures:
                    raise AssertionError("Browser acceptance failures: " + "; ".join(failures))
        finally:
            server.shutdown()
            server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18766)
    parser.add_argument("--screenshots", type=Path, default=Path(tempfile.gettempdir()) / "pursuit-browser-review")
    arguments = parser.parse_args()
    verify(arguments.archive, arguments.port, arguments.screenshots)
    print(f"Static archive browser review: PASS; screenshots={arguments.screenshots}")


if __name__ == "__main__":
    main()

