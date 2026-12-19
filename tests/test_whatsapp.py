import sys
import types
import unittest
import hmac
from hashlib import sha256
from unittest.mock import patch

from pursuit import recovery
from pursuit.api_lambda_handler import pending_whatsapp_recipients
from pursuit.commands import CommandProcessor
from pursuit.core import Activity, Event
from pursuit.repository import DynamoDBRepository, InMemoryRepository
from pursuit.api import handle as api_handle
from pursuit import api_lambda_handler
from pursuit.whatsapp import handle, parse_message


class FakeValidator:
    accepted = True
    def __init__(self, token): self.token = token
    def validate(self, url, params, signature):
        self.url, self.params, self.signature = url, params, signature
        return type(self).accepted


def twilio_stub():
    package = types.ModuleType("twilio")
    request_validator = types.ModuleType("twilio.request_validator")
    request_validator.RequestValidator = FakeValidator
    package.request_validator = request_validator
    return {"twilio": package, "twilio.request_validator": request_validator}


class WhatsAppTests(unittest.TestCase):
    def setUp(self):
        self.repository = InMemoryRepository()
        self.repository.phone_hash_key = b"lookup-key"
        self.processor = CommandProcessor(self.repository)
        event = Event("test event", (
            Activity("arrival", 20, 900, (850, 1000)),
            Activity("photos", 20, 920, (920, 1100), deps=("arrival",), resources=("camera",)),
        ), (("camera", 900, 1100),))
        self.processor.execute("evt", "create", {"type": "create_event", "event": event,
            "participants": {"arrival": "shuttle", "photos": "photographer"},
            "memberships": {"coord": {"role": "COORDINATOR", "participant": None}}})
        self.processor.execute("evt", "assign", {"type": "assign_member", "subject": "photo-sub",
            "role": "PARTICIPANT", "participant": "photographer", "whatsapp_number": "+15555550123",
            "_authenticated_subject": "coord"})
        self.repository.register_whatsapp("+15555550123", "evt", "photo-sub", "photographer")
        self.webhook = {"rawPath": "/webhooks/twilio/whatsapp", "rawQueryString": "",
            "headers": {"x-twilio-signature": "signed"}, "isBase64Encoded": False,
            "body": "MessageSid=SM123&From=whatsapp%3A%2B15555550123&To=whatsapp%3A%2B14155238886&Body=DELAY+photos+TO+16%3A00"}

    def call_webhook(self, event=None):
        import os
        with patch.dict(os.environ, {"PURSUIT_TWILIO_WEBHOOK_URL": "https://api.example/webhooks/twilio/whatsapp"}), \
             patch.dict(sys.modules, twilio_stub()):
            return handle(event or self.webhook, self.processor, self.repository,
                          {"auth_token": "test", "phone_lookup_key": "lookup-key",
                           "whatsapp_from": "whatsapp:+14155238886"})

    def test_verified_message_becomes_draft_without_changing_accepted_plan(self):
        before = self.processor.read("evt")
        response = self.call_webhook()
        after = self.processor.read("evt")
        self.assertEqual(response["statusCode"], 200)
        self.assertIn("coordinator must review", response["body"])
        self.assertEqual(before["accepted_plan"], after["accepted_plan"])
        self.assertEqual(after["whatsapp_drafts"][0]["status"], "PENDING")

    def test_duplicate_sid_is_idempotent_and_conflicting_body_is_refused(self):
        self.call_webhook()
        revision = self.processor.read("evt")["revision"]
        self.call_webhook()
        self.assertEqual(self.processor.read("evt")["revision"], revision)
        conflicting = dict(self.webhook, body=self.webhook["body"].replace("16%3A00", "16%3A10"))
        self.assertEqual(self.call_webhook(conflicting)["statusCode"], 409)
        self.assertEqual(len(self.processor.read("evt")["whatsapp_drafts"]), 1)

    def test_invalid_signature_does_not_read_or_mutate_event(self):
        FakeValidator.accepted = False
        try:
            revision = self.processor.read("evt")["revision"]
            self.assertEqual(self.call_webhook()["statusCode"], 403)
            self.assertEqual(self.processor.read("evt")["revision"], revision)
        finally:
            FakeValidator.accepted = True

    def test_parser_refuses_unknown_or_other_participant_commitment(self):
        state = self.processor.read("evt")
        with self.assertRaisesRegex(PermissionError, "cannot report"):
            parse_message(state, "photographer", "DELAY arrival TO 16:00", "SM1")
        with self.assertRaisesRegex(ValueError, "not in this event"):
            parse_message(state, "photographer", "DELAY unknown TO 16:00", "SM2")

    def test_natural_delay_uses_current_assignment_and_actual_event_time(self):
        state = self.processor.read("evt")
        delay = parse_message(state, "photographer", "I arrived 35 minutes late.", "SM3")
        self.assertEqual(delay.commitment_id, "photos")
        self.assertEqual(delay.actual_start, 955)
        self.assertEqual(delay.assumption, "observed:photos")
        shuttle = parse_message(state, "shuttle", "The shuttle is delayed by 20 minutes.", "SM4")
        self.assertEqual(shuttle.commitment_id, "arrival")
        self.assertEqual(shuttle.actual_start, 920)
        with self.assertRaisesRegex(PermissionError, "named commitment"):
            parse_message(state, "photographer", "The shuttle is delayed by 20 minutes.", "SM10")

    def test_natural_delay_uses_latest_accepted_plan_not_fixture_start(self):
        from dataclasses import replace
        state = self.processor.read("evt")
        accepted = state["accepted_plan"]
        commitments = tuple(replace(item, start=960) if item.commitment_id == "photos" else item
                            for item in accepted.commitments)
        state["accepted_plan"] = replace(accepted, commitments=commitments)
        report = parse_message(state, "photographer", "I arrived 15 minutes late.", "SM9")
        self.assertEqual(report.actual_start, 975)

    def test_future_delay_is_not_misrepresented_as_an_observed_fact(self):
        state = self.processor.read("evt")
        with self.assertRaisesRegex(ValueError, "future estimate"):
            parse_message(state, "photographer", "I will arrive 35 minutes late.", "SM11")

    def test_natural_earliest_arrival_requires_explicit_ampm_and_assignment(self):
        state = self.processor.read("evt")
        change = parse_message(state, "photographer", "The photographer cannot arrive before 4 PM.", "SM5")
        self.assertEqual(change.window_updates, (("photos", 960, 1100),))
        with self.assertRaisesRegex(ValueError, "not in this event"):
            parse_message(state, "photographer", "The makeup artist cannot arrive before 4 PM.", "SM6")
        with self.assertRaises(ValueError):
            parse_message(state, "photographer", "The photographer cannot arrive before 4.", "SM7")

    def test_ambiguous_ownership_requests_clarification_without_mutation(self):
        state = self.processor.read("evt")
        state["participants"]["arrival"] = "photographer"
        with self.assertRaisesRegex(ValueError, "name the assigned commitment"):
            parse_message(state, "photographer", "I arrived 10 minutes late.", "SM8")
        self.assertEqual(len(self.processor.read("evt")["whatsapp_drafts"]), 0)

    def test_signature_parameters_keep_duplicates_and_sensitive_fields_are_unambiguous(self):
        from pursuit.whatsapp import _params
        params = _params({"body": "MessageSid=SM1&Tag=first&Tag=second"})
        self.assertEqual(params["Tag"], ["first", "second"])
        with patch.dict("os.environ", {"PURSUIT_TWILIO_WEBHOOK_URL": "https://api.example/webhooks/twilio/whatsapp"}), \
             patch.dict(sys.modules, twilio_stub()):
            duplicate = dict(self.webhook, body=self.webhook["body"] + "&MessageSid=SM2")
            self.assertEqual(handle(duplicate, self.processor, self.repository,
                {"auth_token":"test", "phone_lookup_key":"lookup-key",
                 "whatsapp_from":"whatsapp:+14155238886"})["statusCode"], 400)

    def test_member_and_phone_lookup_commit_as_one_local_transition(self):
        before = self.processor.read("evt")["revision"]
        result = self.processor.execute("evt", "assign-phone", {"type": "assign_member",
            "subject": "shuttle-sub", "role": "PARTICIPANT", "participant": "shuttle",
            "whatsapp_number": "+15555550124", "_authenticated_subject": "coord"})
        self.assertEqual(result["status"], "MEMBER_ASSIGNED")
        self.assertEqual(self.repository.find_whatsapp("+15555550124"), ("evt", "shuttle-sub", "shuttle"))
        self.assertEqual(self.processor.read("evt")["revision"], before + 1)

    def test_number_already_bound_elsewhere_cannot_change_event_membership(self):
        self.processor.execute("evt2", "create2", {"type": "create_event", "event": Event("other", (
            Activity("photos", 20, 920, (920, 1100)),), ()), "participants": {"photos": "other-photo"},
            "memberships": {"coord2": {"role": "COORDINATOR", "participant": None}}})
        before = self.processor.read("evt2")["revision"]
        with self.assertRaisesRegex(Exception, "already registered"):
            self.processor.execute("evt2", "conflicting-phone", {"type": "assign_member",
                "subject": "other-sub", "role": "PARTICIPANT", "participant": "other-photo",
                "whatsapp_number": "+15555550123", "_authenticated_subject": "coord2"})
        self.assertNotIn("other-sub", self.processor.read("evt2")["memberships"])
        self.assertEqual(self.processor.read("evt2")["revision"], before)

    def test_dynamodb_commit_places_phone_binding_with_state_and_receipt(self):
        class Client:
            def transact_write_items(self, **kwargs): self.actions = kwargs["TransactItems"]
        client = Client()
        repo = DynamoDBRepository(client, "pursuit-dev-state", b"private-key")
        repo.commit("evt", 1, {"sample": "state"}, "assign", "hash", {"status": "ok"},
                    whatsapp_registration=("+15555550123", "evt", "sub", "photo"))
        registrations = [action["Put"]["Item"] for action in client.actions
                         if action.get("Put", {}).get("Item", {}).get("kind", {}).get("S") == "WHATSAPP_REGISTRATION"]
        self.assertEqual(len(client.actions), 3)
        self.assertEqual(len(registrations), 1)

    def test_reassigning_membership_without_phone_field_preserves_registration(self):
        self.processor.execute("evt", "refresh-membership", {"type": "assign_member", "subject": "photo-sub",
            "role": "PARTICIPANT", "participant": "photographer", "_authenticated_subject": "coord"})
        self.assertEqual(self.processor.read("evt")["memberships"]["photo-sub"]["whatsapp_number"], "+15555550123")

    def test_coordinator_confirmation_records_disruption_via_engine(self):
        self.call_webhook()
        import os
        request = {"rawPath": "/events/evt/whatsapp/drafts/SM123/confirm", "routeKey": "POST /events/{eventId}/whatsapp/drafts/{draftId}/confirm",
            "pathParameters": {"eventId": "evt", "draftId": "SM123"},
            "requestContext": {"http": {"method": "POST"}, "authorizer": {"jwt": {
                "claims": {"iss": "https://issuer", "client_id": "client", "token_use": "access",
                    "sub": "coord", "exp": "9999999999", "nbf": "0", "cognito:groups": "pursuit-coordinators"},
                "scopes": "pursuit/write"}}},
            "headers": {"idempotency-key": "confirm-SM123"}, "body": "{}"}
        with patch.dict(os.environ, {"PURSUIT_COGNITO_ISSUER": "https://issuer", "PURSUIT_COGNITO_CLIENT_ID": "client"}):
            result = api_handle(request, self.processor)
        state = self.processor.read("evt")
        self.assertEqual(result["statusCode"], 200)
        self.assertIn('"status":"RECORDED"', result["body"])
        self.assertEqual(state["whatsapp_drafts"][0]["status"], "CONFIRMED")
        self.assertEqual(state["incoming_disruptions"][0].assumption, "observed:photos")
        self.assertEqual(state["accepted_plan"].version, 1)

    def test_only_coordinator_can_read_draft_queue(self):
        import os
        self.call_webhook()
        request = {"rawPath": "/events/evt/whatsapp/drafts", "pathParameters": {"eventId": "evt"},
            "requestContext": {"http": {"method": "GET"}, "authorizer": {"jwt": {
                "claims": {"iss": "https://issuer", "client_id": "client", "token_use": "access",
                    "sub": "photo-sub", "exp": "9999999999", "nbf": "0", "cognito:groups": "pursuit-participants"},
                "scopes": "pursuit/read"}}}, "headers": {}}
        with patch.dict(os.environ, {"PURSUIT_COGNITO_ISSUER": "https://issuer", "PURSUIT_COGNITO_CLIENT_ID": "client"}):
            response = api_handle(request, self.processor)
        self.assertEqual(response["statusCode"], 403)
        self.assertEqual(self.processor.read("evt")["whatsapp_drafts"][0]["status"], "PENDING")

    def test_lambda_confirmation_runs_recovery_and_returns_real_candidate(self):
        import os
        self.call_webhook()
        request = {"rawPath": "/events/evt/whatsapp/drafts/SM123/confirm",
            "routeKey": "POST /events/{eventId}/whatsapp/drafts/{draftId}/confirm",
            "pathParameters": {"eventId": "evt", "draftId": "SM123"},
            "requestContext": {"http": {"method": "POST"}, "authorizer": {"jwt": {
                "claims": {"iss": "https://issuer", "client_id": "client", "token_use": "access",
                    "sub": "coord", "exp": "9999999999", "nbf": "0", "cognito:groups": "pursuit-coordinators"},
                "scopes": "pursuit/write"}}},
            "headers": {"idempotency-key": "lambda-confirm-SM123"}, "body": "{}"}
        with patch.dict(os.environ, {"PURSUIT_TABLE": "pursuit-dev-state",
                "PURSUIT_COGNITO_ISSUER": "https://issuer", "PURSUIT_COGNITO_CLIENT_ID": "client"}), \
             patch.object(api_lambda_handler, "DynamoDBRepository", side_effect=lambda client, table: self.repository), \
             patch.object(api_lambda_handler.boto3, "client", return_value=object()):
            response = api_lambda_handler._process(request, None)
        body = __import__("json").loads(response["body"])
        self.assertEqual(response["statusCode"], 200)
        self.assertEqual(body["disruption_status"], "RECORDED")
        self.assertEqual(body["status"], "PROPOSED")
        self.assertIn(body["search_status"], ("OPTIMAL", "FEASIBLE", "SEARCH_EXHAUSTED"))
        self.assertEqual(self.processor.read("evt")["accepted_plan"].version, 1)

    def test_notification_selection_skips_valid_existing_approval(self):
        proposal = types.SimpleNamespace(state=types.SimpleNamespace(value="PROPOSED"), proposal_id="p",
            requirements=(types.SimpleNamespace(participant="shuttle"), types.SimpleNamespace(participant="photo")))
        state = {"valid_approvals": {"p": ("shuttle",)}, "memberships": {
            "s": {"role": "PARTICIPANT", "participant": "shuttle", "whatsapp_number": "+15555550124"},
            "p": {"role": "PARTICIPANT", "participant": "photo", "whatsapp_number": "+15555550125"}}}
        self.assertEqual(pending_whatsapp_recipients(state, proposal),
            {"photo": [("p", "+15555550125")]})

    def test_dynamodb_phone_lookup_key_is_hmac_and_does_not_store_number_as_key(self):
        class Client:
            def put_item(self, **kwargs): self.item = kwargs["Item"]
            def get_item(self, **kwargs): return {"Item": self.item}
        client = Client(); repo = DynamoDBRepository(client, "pursuit-dev-state", b"private-key")
        repo.register_whatsapp("+15555550123", "evt", "subject", "photographer")
        expected = hmac.new(b"private-key", b"+15555550123", sha256).hexdigest()
        self.assertEqual(client.item["PK"]["S"], f"WHATSAPP#{expected}")
        self.assertNotIn("+15555550123", client.item["PK"]["S"])
        self.assertEqual(repo.find_whatsapp("+15555550123"), ("evt", "subject", "photographer"))


if __name__ == "__main__":
    unittest.main()
