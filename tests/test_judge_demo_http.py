import json
from http.server import ThreadingHTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import unittest

from pursuit.judge_demo import JudgeDemo
from pursuit.local_server import Handler, PursuitService


class JudgeDemoHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Handler.service = PursuitService("LOCAL")
        Handler.judge_demo = JudgeDemo()
        Handler.log_message = lambda self, fmt, *args: None
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = Request(self.base + path, data=data, method="GET" if data is None else "POST",
                          headers={"Content-Type": "application/json"} if data else {})
        try:
            with urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read()) if path.startswith("/api/") else response.read()
        except HTTPError as error:
            return error.code, json.loads(error.read())

    def test_guided_route_serves_page_and_executes_the_complete_sequence(self):
        status, page = self.request("/judge.html")
        self.assertEqual(status, 200)
        self.assertIn(b"LOCAL SYNTHETIC DEMONSTRATION", page)
        self.assertEqual(self.request("/css/judge.css")[0], 200)
        self.assertEqual(self.request("/js/judge.js")[0], 200)
        self.assertEqual(self.request("/js/judge-state.js")[0], 200)
        status, data = self.request("/api/judge-demo/action", {"action": "start"})
        self.assertEqual((status, data["outcome"]["status"]), (200, "CREATED"))
        for action in ("arrival", "propose_first"):
            status, data = self.request("/api/judge-demo/action", {"action": action})
            self.assertEqual((status, data["outcome"]["status"]), (200, "RECORDED" if action == "arrival" else "PROPOSED"))
        first_id = data["outcome"]["proposal_id"]
        for person in ("shuttle", "photographer"):
            status, data = self.request("/api/judge-demo/action", {"action": "approve", "participant": person})
            self.assertEqual((status, data["outcome"]["status"]), (200, "APPROVED"))
        self.request("/api/judge-demo/action", {"action": "photography_window"})
        status, data = self.request("/api/judge-demo/action", {"action": "propose_second"})
        self.assertEqual(data["state"]["valid_approvals"][data["outcome"]["proposal_id"]], ["shuttle"])
        self.assertEqual(self.request("/api/judge-demo/action", {"action": "activate_old"})[1]["outcome"]["status"], "REJECTED")
        self.assertEqual(self.request("/api/judge-demo/action", {"action": "activate_current"})[1]["outcome"]["status"], "REJECTED")
        self.request("/api/judge-demo/action", {"action": "approve", "participant": "photographer"})
        self.assertEqual(self.request("/api/judge-demo/action", {"action": "activate_current"})[1]["outcome"]["status"], "ACTIVATED")
        self.assertEqual(self.request("/api/judge-demo/action", {"action": "impossible"})[1]["outcome"]["status"], "INFEASIBLE")
        comparison = self.request("/api/judge-demo/action", {"action": "compare"})[1]["outcome"]
        self.assertEqual(comparison["status"], "COMPUTED")
        self.assertEqual(comparison["results"]["commitment"]["invalid_retained_approvals"], 1)
        self.assertEqual(comparison["results"]["participant"]["invalid_retained_approvals"], 0)

    def test_demo_commands_are_refused_in_aws_mode(self):
        previous = Handler.service.mode
        try:
            Handler.service.mode = "AWS"
            status, body = self.request("/api/judge-demo/action", {"action": "start"})
            self.assertEqual(status, 403)
            self.assertIn("LOCAL mode", body["error"])
        finally:
            Handler.service.mode = previous


if __name__ == "__main__":
    unittest.main()
