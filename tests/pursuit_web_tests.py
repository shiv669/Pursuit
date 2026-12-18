"""HTTP acceptance test for a running localhost Pursuit control room."""

import argparse
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request(url, method="GET", body=None):
    raw = None if body is None else json.dumps(body).encode()
    req = Request(url, data=raw, method=method,
                  headers={"Content-Type": "application/json"} if raw else {})
    try:
        with urlopen(req, timeout=5) as response:
            return json.loads(response.read())
    except HTTPError as error:
        raise AssertionError(f"HTTP {error.code}: {error.read().decode()}") from error


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    base = parser.parse_args().url.rstrip("/")
    assert b"Commitment timeline" in urlopen(base, timeout=5).read()
    assert b"Coordinator sign-in" in urlopen(base + "/coordinator.html", timeout=5).read()
    assert b"Coordinator group and event membership" in urlopen(base + "/js/coordinator.js", timeout=5).read()
    assert urlopen(base + "/css/style.css", timeout=5).status == 200
    try:
        urlopen(base + "/auth-config.js", timeout=5)
        raise AssertionError("unconfigured auth settings must not be fabricated")
    except HTTPError as exc:
        assert exc.code == 404
    forged = Request(base + "/api/action", data=b"{}", method="POST",
                     headers={"Content-Type": "application/json", "Origin": "http://localhost.attacker"})
    try:
        urlopen(forged, timeout=5)
        raise AssertionError("cross-site origin was accepted")
    except HTTPError as error:
        assert error.code == 403
        error.read()
    def post(data):
        return request(base + "/api/action", "POST", data)
    state = request(base + "/api/state")
    assert state["mode"] == "LOCAL", state["mode"]
    assert state["event_status"] == "NOT_FOUND" and state["state"] is None, state
    created = post({"action": "initialize"})
    assert created["outcome"]["status"] == "CREATED", created["outcome"]
    assert created["event_status"] == "READY" and created["state"] is not None
    first = post({"action": "disruption", "kind": "shuttle_delay", "arrival": 935})
    assert first["outcome"]["status"] == "RECORDED"
    assert set(first["state"]["blocked_commitments"]) == {"arrival", "photos", "ceremony"}
    prop = post({"action": "proposal"})
    assert prop["outcome"]["status"] == "PROPOSED", prop["outcome"]
    p1 = prop["outcome"]["proposal_id"]
    state = prop["state"]
    old = next(p for p in state["proposals"] if p["proposal_id"] == p1)
    for requirement in old["requirements"]:
        result = post({"action": "approve", "proposal_id": p1,
                       "participant": requirement["participant"]})
        assert result["outcome"]["status"] == "APPROVED", result["outcome"]
    duplicate = post({"action": "approve", "proposal_id": p1,
                      "participant": old["requirements"][0]["participant"]})
    assert duplicate["outcome"]["status"] == "REJECTED", duplicate["outcome"]
    second = post({"action": "disruption", "kind": "photographer_departure", "deadline": 980})
    assert second["outcome"]["status"] == "RECORDED"
    stale_approval = post({"action": "approve", "proposal_id": p1,
                           "participant": old["requirements"][0]["participant"]})
    assert stale_approval["outcome"]["status"] == "REJECTED"
    stale_activation = post({"action": "activate", "proposal_id": p1})
    assert stale_activation["outcome"]["status"] == "REJECTED"
    replacement = post({"action": "proposal"})
    assert replacement["outcome"]["status"] == "PROPOSED", replacement["outcome"]
    p2 = replacement["outcome"]["proposal_id"]
    current = next(p for p in replacement["state"]["proposals"] if p["proposal_id"] == p2)
    retained = set(replacement["state"]["valid_approvals"][p2])
    assert retained == {"shuttle"}, retained
    missing = [r for r in current["requirements"] if r["participant"] not in retained]
    assert {r["participant"] for r in missing} == {"coordinator", "photographer"}
    for requirement in missing:
        answer = post({"action": "approve", "proposal_id": p2,
                       "participant": requirement["participant"]})
        assert answer["outcome"]["status"] == "APPROVED"
    activated = post({"action": "activate", "proposal_id": p2})
    assert activated["outcome"]["status"] == "ACTIVATED", activated["outcome"]
    assert activated["state"]["accepted_plan"]["version"] == 2
    assert not activated["state"]["blocked_commitments"]
    comparison_result = post({"action": "compare", "count": 20})["outcome"]
    comparison = comparison_result["results"]
    sensitivity = {row["affected"]: row["results"] for row in comparison_result["sensitivity"]}
    assert comparison["whole"]["initial_requests"] == comparison["participant"]["initial_requests"] == 20
    assert comparison["whole"]["additional_requests"] == 20
    assert comparison["participant"]["additional_requests"] == 1
    assert sensitivity[0]["whole"]["additional_approval_requests"] == 20
    assert sensitivity[0]["participant"]["additional_approval_requests"] == 0
    assert sensitivity[10]["participant"]["additional_approval_requests"] == 10
    assert sensitivity[20]["whole"]["additional_approval_requests"] == 20
    assert sensitivity[20]["participant"]["additional_approval_requests"] == 20
    imported = post({"action": "import_event", "event_id": "http-import-case", "definition": {
        "name": "Rail depot dispatch", "activities": [{"name": "unload-crates", "duration": 5,
            "start": 10, "window": [0, 30], "state": "ACCEPTED", "deps": [], "resources": ["forklift"]}],
        "resource_windows": [["forklift", 0, 30]], "participants": {"unload-crates": "depot-crew"}}})
    assert imported["outcome"]["status"] == "CREATED"
    assert imported["state"]["event"]["name"] == "Rail depot dispatch"
    assert imported["state"]["event"]["activities"][0]["name"] == "unload-crates"
    print({"HTTP_UI": "PASS", "mode": "LOCAL", "proposal_search": prop["outcome"].get("search_status"),
           "blocked_after_first_disruption": first["state"]["blocked_commitments"],
           "retained_after_second_disruption": sorted(retained),
           "reapproval_requests": sorted(r["participant"] for r in missing),
           "stale_approval": stale_approval["outcome"]["status"],
           "superseded_activation": stale_activation["outcome"]["status"],
           "final_activation": activated["outcome"]["status"],
           "accepted_plan_version": activated["state"]["accepted_plan"]["version"],
           "whole_additional_requests": comparison["whole"]["additional_requests"],
           "pursuit_additional_requests": comparison["participant"]["additional_requests"],
           "generic_import": imported["state"]["event"]["name"]})


if __name__ == "__main__":
    main()
