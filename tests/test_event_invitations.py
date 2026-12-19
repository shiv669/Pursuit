import hashlib
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pursuit.api import handle
from pursuit.commands import CommandProcessor
from pursuit.core import Activity, Event
from pursuit.repository import InMemoryRepository


class EventInvitationTests(unittest.TestCase):
    def setUp(self):
        self.processor = CommandProcessor(InMemoryRepository())
        self.env = patch.dict(os.environ, {"PURSUIT_COGNITO_ISSUER":"https://issuer",
            "PURSUIT_COGNITO_CLIENT_ID":"client", "PURSUIT_FRONTEND_ORIGIN":"https://pursuit.test"})
        self.env.start()
        self.addCleanup(self.env.stop)
        request = self.request("owner", "POST /events", {"event": {
            "name":"Winter event", "activities":[{"name":"photos", "duration":30,
            "start":900,"window":[840,1020]}]}, "participants":{"photos":"photographer"}},
            path="/events", method="POST", key="create")
        response = handle(request, self.processor)
        self.assertEqual(response["statusCode"], 201, response["body"])
        self.event_id = json.loads(response["body"])["event_id"]

    def request(self, sub, route, body=None, *, path=None, method="POST", key="key"):
        paths = {"POST /events/{eventId}/invitations":"/events/"+getattr(self,"event_id","pending")+"/invitations",
                 "POST /events/{eventId}/invitations/accept":"/events/"+getattr(self,"event_id","pending")+"/invitations/accept"}
        target = path or paths.get(route, "/events/"+getattr(self,"event_id","pending"))
        event_id = target.split("/")[2] if target.startswith("/events/") else None
        return {"rawPath":target,"routeKey":route,"pathParameters":{"eventId":event_id},
            "headers":{"Idempotency-Key":key},"body":json.dumps(body or {}),
            "requestContext":{"http":{"method":method},"authorizer":{"jwt":{
                "claims":{"iss":"https://issuer","client_id":"client","token_use":"access",
                    "sub":sub,"exp":"4102444800"},"scopes":["pursuit/read","pursuit/write"]}}}}

    def test_unprivileged_signup_can_create_own_event_without_role_claim(self):
        created = self.processor.repository.read(self.event_id)[1]
        self.assertEqual(created["memberships"]["owner"]["role"], "COORDINATOR")

    def test_cloudformation_enables_verified_self_signup_and_protected_invitation_routes(self):
        template=(ROOT/"aws/authenticated-api.yaml").read_text(encoding="utf-8")
        self.assertIn("AllowAdminCreateUserOnly: false",template)
        for route in ("POST /events/{eventId}/invitations", "POST /events/{eventId}/invitations/accept"):
            start=template.index("RouteKey: '"+route+"'")
            block=template[start:start+220]
            self.assertIn("AuthorizationType: JWT",block)
            self.assertIn("AuthorizationScopes: [pursuit/write]",block)

    def test_invitation_is_event_limited_single_use_and_assigns_only_its_label(self):
        issued = handle(self.request("owner","POST /events/{eventId}/invitations",
            {"participant":"photographer"},key="issue"),self.processor)
        self.assertEqual(issued["statusCode"],200,issued["body"])
        data=json.loads(issued["body"]); url=data["invitation_url"]
        token=url.split("#invite=",1)[1]
        aggregate=self.processor.repository.read(self.event_id)[1]
        self.assertNotIn(token,json.dumps(aggregate))
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(),aggregate["invitations"])
        denied=handle(self.request("guest","GET /events/{eventId}",path=f"/events/{self.event_id}",method="GET"),self.processor)
        self.assertEqual(denied["statusCode"],403)
        joined=handle(self.request("guest","POST /events/{eventId}/invitations/accept",
            {"token":token},key="redeem"),self.processor)
        self.assertEqual(joined["statusCode"],200,joined["body"])
        view=handle(self.request("guest","GET /events/{eventId}",path=f"/events/{self.event_id}",method="GET"),self.processor)
        self.assertEqual(view["statusCode"],200)
        self.assertEqual(json.loads(view["body"])["participants"],{"photos":"photographer"})
        replay=handle(self.request("other","POST /events/{eventId}/invitations/accept",
            {"token":token},key="redeem-other"),self.processor)
        self.assertEqual(replay["statusCode"],409)
        escalation=handle(self.request("owner","POST /events/{eventId}/members",
            {"subject":"other","role":"COORDINATOR","participant":None},key="promote"),self.processor)
        self.assertEqual(escalation["statusCode"],403)
        self.assertNotIn("other",self.processor.read(self.event_id)["memberships"])
        other=handle(self.request("guest","POST /events/{eventId}/invitations/accept",
            {"token":token},path="/events/other-event/invitations/accept",key="wrong-event"),self.processor)
        self.assertIn(other["statusCode"],(404,409))

    def test_invitation_expiry_is_enforced_by_command_processor(self):
        now=int(time.time())
        with patch("pursuit.commands.time.time",return_value=now):
            issued=self.processor.execute(self.event_id,"expired-invite-issue",{
                "type":"issue_invitation","participant":"photographer","token_digest":"a"*64,
                "expires_at_epoch":now+3600,"_authenticated_subject":"owner"})
        self.assertEqual(issued["status"],"INVITATION_CREATED")
        with patch("pursuit.commands.time.time",return_value=now+3601):
            joined=self.processor.execute(self.event_id,"expired-invite-use",{
                "type":"redeem_invitation","token_digest":"a"*64,"_authenticated_subject":"late"})
        self.assertEqual(joined["status"],"REJECTED")
        self.assertNotIn("late",self.processor.read(self.event_id)["memberships"])


if __name__ == "__main__":
    unittest.main()
