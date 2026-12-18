import unittest

from pursuit.judge_demo import JudgeDemo


class JudgeDemoTests(unittest.TestCase):
    def test_guided_recovery_uses_real_transitions_and_retains_only_valid_approval(self):
        demo = JudgeDemo()
        self.assertEqual(demo.act("start")["status"], "CREATED")
        before = demo.state()["state"]["accepted_plan"]
        self.assertEqual(demo.act("arrival")["status"], "RECORDED")
        first = demo.act("propose_first")
        self.assertEqual(first["status"], "PROPOSED")
        state = demo.state()["state"]
        proposal = next(p for p in state["proposals"] if p.proposal_id == first["proposal_id"])
        self.assertEqual({c.commitment_id for c in proposal.changes}, {"arrival", "photos"})
        self.assertEqual({r.participant for r in proposal.requirements}, {"shuttle", "photographer"})
        self.assertEqual(demo.act("approve", "shuttle")["status"], "APPROVED")
        self.assertEqual(demo.act("approve", "photographer")["status"], "APPROVED")
        self.assertEqual(demo.act("photography_window")["status"], "RECORDED")
        second = demo.act("propose_second")
        self.assertEqual(second["status"], "PROPOSED")
        state = demo.state()["state"]
        self.assertEqual(set(state["valid_approvals"][second["proposal_id"]]), {"shuttle"})
        self.assertEqual(set(state["approvals_requiring_reconsideration"][second["proposal_id"]]), {"photographer"})
        self.assertEqual(state["accepted_plan"], before)
        self.assertEqual(demo.act("activate_old")["status"], "REJECTED")
        self.assertEqual(demo.act("activate_current")["status"], "REJECTED")
        self.assertEqual(demo.act("approve", "photographer")["status"], "APPROVED")
        self.assertEqual(demo.act("activate_current")["status"], "ACTIVATED")
        final = demo.state()["state"]
        self.assertEqual(final["accepted_plan"].version, 2)
        self.assertFalse(final["blocked_commitments"])
        self.assertNotEqual(final["accepted_plan"], before)

    def test_impossible_recovery_is_refused_without_changing_accepted_plan(self):
        result = JudgeDemo().act("impossible")
        self.assertEqual(result["status"], "INFEASIBLE")
        self.assertTrue(result["accepted_plan_preserved"])

    def test_approval_request_requires_named_demo_participant(self):
        demo = JudgeDemo()
        demo.act("start")
        demo.act("arrival")
        demo.act("propose_first")
        with self.assertRaisesRegex(ValueError, "simulated shuttle or photographer"):
            demo.act("approve", "coordinator")

    def test_alternate_arrival_can_leave_photo_time_unchanged_but_invalidate_assumption(self):
        demo = JudgeDemo()
        demo.act("start")
        before = demo.state()["state"]["accepted_plan"]
        demo.act("arrival", value=945)
        first = demo.act("propose_first")
        first_state = demo.state()["state"]
        p1 = next(p for p in first_state["proposals"] if p.proposal_id == first["proposal_id"])
        photo_change_1 = next(change for change in p1.changes if change.commitment_id == "photos")
        for person in ("shuttle", "photographer"):
            demo.act("approve", person)
        demo.act("photography_window", value=960)
        second = demo.act("propose_second")
        second_state = demo.state()["state"]
        p2 = next(p for p in second_state["proposals"] if p.proposal_id == second["proposal_id"])
        photo_change_2 = next(change for change in p2.changes if change.commitment_id == "photos")
        self.assertEqual(photo_change_1.after_start, 965)
        self.assertEqual(photo_change_2.after_start, photo_change_1.after_start)
        self.assertEqual(second_state["valid_approvals"][second["proposal_id"]], ("shuttle",))
        self.assertEqual(second_state["approvals_requiring_reconsideration"][second["proposal_id"]], ("photographer",))
        old_requirement = next(r for r in p1.requirements if r.participant == "photographer")
        new_requirement = next(r for r in p2.requirements if r.participant == "photographer")
        self.assertEqual(dict(old_requirement.assumptions).get("window:photos"), 1)
        self.assertEqual(dict(new_requirement.assumptions).get("window:photos"), 2)
        self.assertEqual(demo.act("activate_old")["status"], "REJECTED")
        self.assertEqual(demo.act("activate_current")["status"], "REJECTED")
        self.assertEqual(demo.state()["state"]["accepted_plan"], before)
        self.assertEqual(demo.act("approve", "photographer")["status"], "APPROVED")
        self.assertEqual(demo.act("activate_current")["status"], "ACTIVATED")
        final_state = demo.state()["state"]
        final_photos = next(c for c in final_state["accepted_plan"].commitments if c.commitment_id == "photos")
        self.assertEqual(final_photos.start, photo_change_1.after_start)
        self.assertEqual(final_state["accepted_plan"].version, 2)
        with self.assertRaises(ValueError):
            demo.act("arrival", value=10000)


if __name__ == "__main__":
    unittest.main()
