import unittest

from scripts.live_acceptance import resolve_auth_route, validate_auth_routes


class AuthRouteResolutionTests(unittest.TestCase):
    def setUp(self):
        self.config = {"redirectUris": {
            "coordinator": "https://pursuit.example/coordinator.html",
            "participant": "https://pursuit.example/participant.html",
        }, "apiBaseUrl":"https://api.example", "cognitoDomain":"https://auth.example",
            "userPoolId":"pool", "clientId":"client", "issuer":"https://issuer.example"}

    def test_coordinator_uses_coordinator_callback(self):
        route = resolve_auth_route("coordinator", self.config)
        self.assertEqual(route["application_role"], "coordinator")
        self.assertEqual(route["product_route"], "/coordinator.html")
        self.assertEqual(route["callback_url"], self.config["redirectUris"]["coordinator"])

    def test_photographer_and_shuttle_keep_distinct_identity_with_participant_route(self):
        photographer = resolve_auth_route("photographer", self.config)
        shuttle = resolve_auth_route("shuttle", self.config)
        self.assertEqual(photographer["application_role"], "participant")
        self.assertEqual(shuttle["application_role"], "participant")
        self.assertNotEqual(photographer["identity"], shuttle["identity"])
        self.assertEqual(photographer["callback_url"], shuttle["callback_url"])

    def test_arbitrary_participant_identity_uses_participant_callback(self):
        route = resolve_auth_route("additional-participant", self.config)
        self.assertEqual(route["identity"], "additional-participant")
        self.assertEqual(route["product_route"], "/participant.html")

    def test_missing_route_fails_descriptively_without_configuration_values(self):
        with self.assertRaisesRegex(ValueError, "application role 'participant'") as raised:
            resolve_auth_route("photographer", {"redirectUris": {"coordinator": "https://private.invalid"}})
        self.assertNotIn("private.invalid", str(raised.exception))

    def test_required_routes_are_validated_before_browser_start(self):
        invalid = {**self.config, "redirectUris": {"coordinator": "https://pursuit.example/coordinator.html"}}
        with self.assertRaisesRegex(ValueError, "participant"):
            validate_auth_routes(invalid)


if __name__ == "__main__":
    unittest.main()
