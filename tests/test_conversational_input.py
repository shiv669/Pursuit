import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pursuit.api import handle
from pursuit.commands import CommandProcessor
from pursuit.core import Activity, Event
from pursuit.disruption_language import interpret_event_message
from pursuit.recovery import ObservedDisruption
from pursuit.repository import InMemoryRepository


class ConversationalDraftTests(unittest.TestCase):
    def setUp(self):
        self.processor = CommandProcessor(InMemoryRepository())
        event = Event("Harbor winter gathering", (
            Activity("arrival", 20, 900, (850, 1050)),
            Activity("photos", 30, 920, (920, 1100), deps=("arrival",), resources=("camera",)),
            Activity("loading_dock", 20, 940, (900, 1100), resources=("lift",)),
        ), (("camera", 900, 1100), ("lift", 900, 1100)))
        self.processor.execute("chat-test", "create", {"type":"create_event", "event":event,
            "participants":{"arrival":"shuttle", "photos":"photographer", "loading_dock":"crew"},
            "memberships":{"coord":{"role":"COORDINATOR", "participant":None}}})
        for subject, label in (("photo", "photographer"), ("shuttle", "shuttle"), ("crew", "crew")):
            self.processor.execute("chat-test", f"assign-{subject}", {"type":"assign_member",
                "subject":subject, "role":"PARTICIPANT", "participant":label,
                "_authenticated_subject":"coord"})
        self.event_id = "chat-test"

    def test_photography_alias_resolves_to_photos_activity_not_arrival(self):
        state = self.processor.read(self.event_id)
        result = interpret_event_message(state,
            "Photography available from 3:55 PM until 6:20 PM", state["revision"])
        self.assertEqual(result["decision"], "DRAFT")
        self.assertEqual(result["target"], "photos")
        self.assertEqual(result["disruption"].window_updates, (("photos", 955, 1100),))

    def test_dynamic_unfamiliar_activity_and_resource_names(self):
        state = self.processor.read(self.event_id)
        activity = interpret_event_message(state,
            "Loading dock available from 14:15 until 16:30", state["revision"])
        resource = interpret_event_message(state,
            "Shared resource lift available from 14:20 until 16:00", state["revision"])
        self.assertEqual(activity["target"], "loading_dock")
        self.assertEqual(resource["target_kind"], "resource_window")
        self.assertEqual(resource["target"], "lift")

    def test_hour_late_message_clarifies_estimate_and_maps_observation_to_assigned_activity(self):
        state=self.processor.read(self.event_id)
        estimated=interpret_event_message(state,"I will be an hour late",state["revision"],participant="photographer")
        self.assertEqual((estimated["decision"],estimated["certainty"]),("CLARIFY","ESTIMATE"))
        self.assertIn("confirm the actual time",estimated["reason"])
        observed=interpret_event_message(state,"I arrived an hour late",state["revision"],participant="photographer")
        self.assertEqual((observed["decision"],observed["target"]),("DRAFT","photos"))
        self.assertEqual(observed["disruption"].actual_start,980)

    def test_ambiguous_invalid_future_and_unauthorized_inputs_clarify(self):
        state = self.processor.read(self.event_id)
        for text in ("Photography availability changed", "Photos available from 25:80 until 18:00",
                     "Photos available from 5:30 PM until 4:00 PM",
                     "Photographer will arrive 20 minutes late"):
            result = interpret_event_message(state, text, state["revision"])
            self.assertEqual(result["decision"], "CLARIFY", text)
        result = interpret_event_message(state, "Arrival available from 15:00 until 17:00",
                                         state["revision"], participant="photographer")
        self.assertEqual(result["decision"], "CLARIFY")

    def request(self, role, subject, path, body, route, key="req"):
        groups = "pursuit-coordinators" if role == "COORDINATOR" else "pursuit-participants"
        return {"rawPath":path, "routeKey":route, "pathParameters":{"eventId":self.event_id},
            "headers":{"idempotency-key":key}, "body":json.dumps(body),
            "requestContext":{"http":{"method":"POST"},"authorizer":{"jwt":{
                "claims":{"iss":"https://issuer", "client_id":"client", "token_use":"access",
                    "sub":subject, "exp":"4102444800", "cognito:groups":groups},
                "scopes":["pursuit/write"]}}}}

    def test_preview_does_not_mutate_and_participant_submission_is_authorized(self):
        with patch.dict(os.environ, {"PURSUIT_COGNITO_ISSUER":"https://issuer",
                                     "PURSUIT_COGNITO_CLIENT_ID":"client"}):
            before = self.processor.read(self.event_id)
            preview = handle(self.request("COORDINATOR", "coord",
                f"/events/{self.event_id}/disruption-drafts/preview",
                {"message":"Photography available from 3:55 PM until 6:20 PM"},
                "POST /events/{eventId}/disruption-drafts/preview"), self.processor)
            self.assertEqual(preview["statusCode"], 200)
            payload = json.loads(preview["body"])
            self.assertEqual(payload["target"], "photos")
            self.assertEqual(before["revision"], self.processor.read(self.event_id)["revision"])
            self.assertEqual(before["accepted_plan"], self.processor.read(self.event_id)["accepted_plan"])

            sent = handle(self.request("PARTICIPANT", "photo",
                f"/events/{self.event_id}/disruption-drafts",
                {"message":"Photography available from 3:55 PM until 6:20 PM",
                 "expected_revision":before["revision"]},
                "POST /events/{eventId}/disruption-drafts", "send-report"), self.processor)
            self.assertEqual(sent["statusCode"], 200, sent["body"])
            report = json.loads(sent["body"])
            self.assertEqual(report["decision"], "SUBMITTED")
            after = self.processor.read(self.event_id)
            self.assertEqual(before["accepted_plan"], after["accepted_plan"])
            self.assertEqual(after["whatsapp_drafts"][-1]["status"], "PENDING")

            denied = handle(self.request("PARTICIPANT", "photo",
                f"/events/{self.event_id}/disruption-drafts/preview",
                {"message":"Arrival available from 15:00 until 17:00"},
                "POST /events/{eventId}/disruption-drafts/preview", "wrong-commitment"), self.processor)
            self.assertEqual(json.loads(denied["body"])["decision"], "CLARIFY")

    def test_stale_report_is_refused_without_mutation(self):
        with patch.dict(os.environ, {"PURSUIT_COGNITO_ISSUER":"https://issuer",
                                     "PURSUIT_COGNITO_CLIENT_ID":"client"}):
            revision = self.processor.read(self.event_id)["revision"]
            self.processor.execute(self.event_id, "changed", {"type":"record_disruption",
                "disruption":ObservedDisruption("other","observed:arrival",1,
                    ("arrival",),actual_start=930,commitment_id="arrival")})
            changed = self.processor.read(self.event_id)
            response = handle(self.request("PARTICIPANT", "photo",
                f"/events/{self.event_id}/disruption-drafts",
                {"message":"Photography available from 3:55 PM until 6:20 PM", "expected_revision":revision},
                "POST /events/{eventId}/disruption-drafts", "stale-report"), self.processor)
            self.assertEqual(response["statusCode"], 409)
            after = self.processor.read(self.event_id)
            self.assertEqual(changed["revision"], after["revision"])
            self.assertEqual(changed["whatsapp_drafts"], after["whatsapp_drafts"])

    def test_coordinator_record_rejects_revision_changed_after_preview(self):
        before = self.processor.read(self.event_id)
        draft = interpret_event_message(before,
            "Photography available from 3:55 PM until 6:20 PM", before["revision"])
        self.processor.execute(self.event_id, "concurrent-change", {"type":"record_disruption",
            "disruption":ObservedDisruption("other","observed:arrival",1,
                ("arrival",),actual_start=930,commitment_id="arrival")})
        result = self.processor.execute(self.event_id, "stale-coordinator-report", {
            "type":"record_disruption", "disruption":draft["disruption"],
            "expected_revision":draft["based_on_revision"]})
        after = self.processor.read(self.event_id)
        self.assertEqual(result["status"], "REJECTED")
        self.assertIn("event changed after this report was interpreted", result["reason"])
        self.assertEqual(len(after["incoming_disruptions"]), 1)


if __name__ == "__main__":
    unittest.main()
