"""Adversarial unit tests for the API authorization boundary.

Authorizer claims here are simulated API Gateway context, not live Cognito proof.
"""

import json
import os
from unittest.mock import patch

import pursuit_core as core
from pursuit_api import handle
from pursuit_commands import CommandProcessor
from pursuit_repository import InMemoryRepository


ISSUER = "https://cognito-idp.ap-southeast-2.amazonaws.com/ap-southeast-2_test"
CLIENT = "public-client-id"


class RevokeMembershipDuringCommit:
    def __init__(self, base, administrator):
        self.base = base
        self.administrator = administrator
        self.command_id = None

    def read(self, event_id):
        return self.base.read(event_id)

    def receipt(self, event_id, command_id):
        return self.base.receipt(event_id, command_id)

    def commit(self, event_id, expected_revision, state, command_id, request_hash, outcome):
        if command_id == self.command_id:
            self.command_id = None
            self.administrator.execute(event_id, "concurrent-role-change", {
                "type": "assign_member", "subject": "vendor-sub", "role": "COORDINATOR"})
        return self.base.commit(event_id, expected_revision, state, command_id, request_hash, outcome)


def gateway(subject, *, scopes=("pursuit/read", "pursuit/write"), group=None,
            issuer=ISSUER, client=CLIENT, token_use="access", exp=4102444800):
    claims = {"sub": subject, "iss": issuer, "client_id": client,
              "token_use": token_use, "exp": str(exp), "nbf": "1"}
    claims["cognito:groups"] = [group or ("pursuit-coordinators" if subject == "coord-sub" else "pursuit-participants")]
    return {"requestContext": {"http": {"method": "GET"},
        "authorizer": {"jwt": {"claims": claims, "scopes": list(scopes)}}}}


def call(processor, subject, route, path, *, method="POST", body=None,
         command_id="cmd", event_id="winter-test", proposal_id="recovery-1", **auth):
    request = gateway(subject, **auth)
    request["requestContext"]["http"]["method"] = method
    request["routeKey"] = route
    request["rawPath"] = path
    request["pathParameters"] = {"eventId": event_id, "proposalId": proposal_id}
    request["headers"] = {"Idempotency-Key": command_id}
    request["body"] = json.dumps(body or {})
    result = handle(request, processor)
    return result["statusCode"], json.loads(result["body"])


def assert_denied(processor, subject, route, path, **kwargs):
    before = processor.repository.read("winter-test")
    status, result = call(processor, subject, route, path, **kwargs)
    assert status in (403, 404, 409), (status, result)
    after = processor.repository.read("winter-test")
    assert before == after, "denied request changed authoritative event state"


def main():
    with patch.dict(os.environ, {"PURSUIT_COGNITO_ISSUER": ISSUER,
                                 "PURSUIT_COGNITO_CLIENT_ID": CLIENT}):
        processor = CommandProcessor(InMemoryRepository())
        # Anonymous, wrong issuer/client/token type, expired token, and wrong scope.
        empty = {"routeKey": "GET /events/{eventId}", "rawPath": "/events/winter-test"}
        assert handle(empty, processor)["statusCode"] == 403
        unauthenticated_write = {"routeKey": "POST /events/{eventId}/activate",
            "rawPath": "/events/winter-test/proposals/recovery-1/activate",
            "pathParameters": {"eventId": "winter-test", "proposalId": "recovery-1"},
            "body": "{}"}
        assert handle(unauthenticated_write, processor)["statusCode"] == 403
        for bad in ({"issuer": "https://attacker.invalid"}, {"client": "other"},
                    {"token_use": "id"}, {"exp": 1}):
            request = gateway("owner", **bad)
            request.update(routeKey="GET /events/{eventId}", rawPath="/events/winter-test",
                           pathParameters={"eventId": "winter-test"})
            assert handle(request, processor)["statusCode"] == 403
        assert call(processor, "owner", "GET /events/{eventId}", "/events/winter-test",
                    method="GET", scopes=("pursuit/write",))[0] == 403

        definition = {"name": "Depot arrival", "activities": [{"name": "unload",
            "duration": 3, "start": 10, "window": [0, 40], "state": "ACCEPTED",
            "deps": [], "resources": []}, {"name": "florist-setup", "duration": 2,
            "start": 25, "window": [0, 50], "state": "ACCEPTED", "deps": [], "resources": []}],
            "resource_windows": []}
        created_status, created = call(processor, "coord-sub", "POST /events", "/events",
            body={"event_id": "winter-test", "event": definition,
                  "participants": {"unload": "shuttle-vendor", "florist-setup": "florist"}},
            group="pursuit-coordinators", command_id="create")
        assert created_status == 201 and created["status"] == "CREATED", created
        assigned = call(processor, "coord-sub", "POST /events/{eventId}/members",
            "/events/winter-test/members", body={"subject": "vendor-sub", "role": "PARTICIPANT",
            "participant": "shuttle-vendor"}, command_id="assign")
        assert assigned[0] == 200 and assigned[1]["status"] == "MEMBER_ASSIGNED", assigned
        florist_assigned = call(processor, "coord-sub", "POST /events/{eventId}/members",
            "/events/winter-test/members", body={"subject": "florist-sub", "role": "PARTICIPANT",
            "participant": "florist"}, command_id="assign-florist")
        assert florist_assigned[0] == 200
        other_event = {"name": "Other event", "activities": [{"name": "dispatch",
            "duration": 2, "start": 3, "window": [0, 20], "state": "ACCEPTED",
            "deps": [], "resources": []}]}
        assert call(processor, "coord-sub", "POST /events", "/events", body={
            "event_id": "other-wedding", "event": other_event,
            "participants": {"dispatch": "other-vendor"}}, group="pursuit-coordinators",
            command_id="create-other")[0] == 201
        assert call(processor, "coord-sub", "POST /events/{eventId}/members",
            "/events/other-wedding/members", body={"subject": "other-sub", "role": "PARTICIPANT",
            "participant": "other-vendor"}, command_id="assign-other", event_id="other-wedding")[0] == 200

        participant_state = call(processor, "vendor-sub", "GET /events/{eventId}",
            "/events/winter-test", method="GET")
        assert participant_state[0] == 200
        view = participant_state[1]
        assert set(view["participants"]) == {"unload"} and "memberships" not in view
        florist_view = call(processor, "florist-sub", "GET /events/{eventId}",
            "/events/winter-test", method="GET")
        assert florist_view[0] == 200 and set(florist_view[1]["participants"]) == {"florist-setup"}
        assert_denied(processor, "stranger", "GET /events/{eventId}",
                      "/events/winter-test", method="GET")
        assert_denied(processor, "vendor-sub", "GET /events/{eventId}",
                      "/events/winter-test", method="GET", group="pursuit-coordinators")
        assert_denied(processor, "vendor-sub", "POST /events/{eventId}/disruptions",
                      "/events/winter-test/disruptions", body={"disruption": {}})

        disruption = {"disruption_id": "late-arrival", "assumption": "unload",
            "version": 1, "affected_commitments": ["unload"], "actual_start": 14}
        recorded = call(processor, "coord-sub", "POST /events/{eventId}/disruptions",
            "/events/winter-test/disruptions", body={"disruption": disruption}, command_id="delay")
        assert recorded[0] == 200 and recorded[1]["status"] == "RECORDED", recorded
        proposal = call(processor, "coord-sub", "POST /events/{eventId}/proposals",
            "/events/winter-test/proposals", body={"proposal_id": "recovery-1"}, command_id="proposal")
        assert proposal[0] == 200 and proposal[1]["status"] == "PROPOSED", proposal

        # The participant identity and approved alias come from membership, not JSON.
        decision = call(processor, "vendor-sub",
            "POST /events/{eventId}/proposals/{proposalId}/decision",
            "/events/winter-test/proposals/recovery-1/decision",
            body={"decision": "APPROVE", "participant": "someone-else"}, command_id="approve")
        assert decision[0] == 200 and decision[1]["status"] == "APPROVED", decision
        duplicate = call(processor, "vendor-sub",
            "POST /events/{eventId}/proposals/{proposalId}/decision",
            "/events/winter-test/proposals/recovery-1/decision",
            body={"decision": "APPROVE"}, command_id="approve")
        assert duplicate == decision, (duplicate, decision)
        assert_denied(processor, "florist-sub",
            "POST /events/{eventId}/proposals/{proposalId}/decision",
            "/events/winter-test/proposals/recovery-1/decision", body={"decision": "APPROVE"})
        assert call(processor, "coord-sub", "POST /events/{eventId}/disruptions",
            "/events/winter-test/disruptions", body={"disruption": {
                "disruption_id": "later-change", "assumption": "unload", "version": 2,
                "affected_commitments": ["unload"], "actual_start": 16}}, command_id="second-delay")[1]["status"] == "RECORDED"
        stale = call(processor, "vendor-sub",
            "POST /events/{eventId}/proposals/{proposalId}/decision",
            "/events/winter-test/proposals/recovery-1/decision",
            body={"decision": "APPROVE"}, command_id="stale-approval")
        assert stale[0] == 409, stale
        assert_denied(processor, "vendor-sub", "POST /events/{eventId}/proposals/{proposalId}/activate",
            "/events/winter-test/proposals/recovery-1/activate", body={})

        other = gateway("vendor-sub")
        other.update(routeKey="GET /events/{eventId}", rawPath="/events/other-event",
                     pathParameters={"eventId": "other-wedding"})
        other["rawPath"] = "/events/other-wedding"
        assert handle(other, processor)["statusCode"] == 403
        forged = call(processor, "vendor-sub", "POST /events/{eventId}/members",
            "/events/winter-test/members", body={"subject": "attacker", "role": "COORDINATOR"})
        assert forged[0] == 403

        # An event unrelated to a known membership cannot be created via guessed IDs.
        assert_denied(processor, "vendor-sub", "POST /events", "/events", body={})

        # Recheck persisted event membership after a concurrent revision conflict.
        repository = processor.repository
        administrator = CommandProcessor(repository)
        racing_repository = RevokeMembershipDuringCommit(repository, administrator)
        racing_processor = CommandProcessor(racing_repository)
        next_proposal = call(racing_processor, "coord-sub", "POST /events/{eventId}/proposals",
            "/events/winter-test/proposals", body={"proposal_id": "race-proposal"},
            command_id="create-race-proposal")
        assert next_proposal[1]["status"] == "PROPOSED", next_proposal
        racing_repository.command_id = "approval-race"
        raced = call(racing_processor, "vendor-sub",
            "POST /events/{eventId}/proposals/{proposalId}/decision",
            "/events/winter-test/proposals/race-proposal/decision",
            body={"decision": "APPROVE"}, command_id="approval-race", proposal_id="race-proposal")
        assert raced[0] == 409 and "membership changed" in raced[1]["reason"], raced
        print({"simulated_authorizer_security_tests": "PASS",
               "valid_coordinator_create_and_membership": "PASS",
               "participant_own_approval": "PASS",
               "forged_participant_body_ignored": "PASS",
               "denied_requests_without_state_change": "PASS",
               "membership_revocation_race_rechecked": "PASS",
               "scope_issuer_client_token_expiry_checks": "PASS",
               "live_cognito_requests": "NOT_RUN"})


if __name__ == "__main__":
    main()
