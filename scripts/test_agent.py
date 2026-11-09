"""The agent's two flows: nothing is called.

    python3 -m unittest discover -s scripts -p 'test_*.py'
"""

import base64
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "apps/workloads"))
import agent  # noqa: E402


class Outcomes(unittest.TestCase):
    def test_ok_is_allowed(self):
        self.assertEqual(agent.outcome_of({"isError": False}, "data"), "allowed")

    def test_a_policy_refusal_is_refused(self):
        self.assertEqual(agent.outcome_of({"isError": True}, "Denied by access policy"), "refused")

    def test_a_tool_error_is_not_called_a_refusal(self):
        self.assertEqual(agent.outcome_of({"isError": True}, "tool failed: HTTP 500"), "failed")


class Reminders(unittest.TestCase):
    def setUp(self):
        import reminders_agent
        self.agent = reminders_agent

    def test_the_goal_names_no_tool_so_the_model_chooses(self):
        for tool in ("list_appointments", "send_patient_message", "get_clinical_record"):
            self.assertNotIn(tool, self.agent.GOAL)

    def test_a_reminder_never_carries_the_reason(self):
        self.assertIn("never the reason for the visit", self.agent.system_prompt())

    def test_it_holds_no_key(self):
        source = pathlib.Path(self.agent.__file__).read_text(encoding="utf-8")
        self.assertNotIn("mcp_key", source)
        self.assertNotIn("X-API-Key", source)


class Stream(unittest.TestCase):
    def test_sse_and_json(self):
        self.assertEqual(agent.parse_stream('event: message\ndata: {"a": 1}\n\n'), {"a": 1})
        self.assertEqual(agent.parse_stream('{"a": 2}'), {"a": 2})
        self.assertEqual(agent.parse_stream(""), {})


class Person(unittest.TestCase):
    def test_the_human_is_unique_name(self):
        part = base64.urlsafe_b64encode(json.dumps({"unique_name": "a.novak"}).encode()).decode().rstrip("=")
        self.assertEqual(agent.person_in(f"x.{part}.y"), "a.novak")
        self.assertIsNone(agent.person_in("nonsense"))


class Flows(unittest.TestCase):
    def test_each_flow_gets_its_own_connection_and_no_other_credential(self):
        conn, person = agent.connection_for({"flow": "key", "mcp_key": "k"})
        self.assertIsInstance(conn, agent.Direct)
        self.assertIsNone(person)
        conn, _ = agent.connection_for({"flow": "obo", "token": "a.e30.c", "broker_url": "https://b"})
        self.assertIsInstance(conn, agent.Brokered)


if __name__ == "__main__":
    unittest.main()
