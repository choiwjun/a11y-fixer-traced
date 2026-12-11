"""End-to-end: run the agent against a scripted model and check what reaches Sentry.

No network and no keys: both the model and Sentry are local stand-ins (tests/fakes.py).
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.fakes import ScriptedModel, SentrySink  # noqa: E402

SCRIPT = [
    # checkout turn
    {"calls": [["check_page", {}]]},
    {"calls": [
        ["replace_element", {"selector": 'img[width="48"]', "html": '<img alt="x">'}],  # matches 2 -> tool error
        ["replace_element", {"selector": ".icon",
                             "html": '<button type="button" class="icon" aria-label="Remove item">x</button>'}],
    ]},
    {"calls": [["finish", {"summary": "Named the remove button."}]]},
    # newsletter turn, same conversation
    {"calls": [["replace_element", {"selector": "html", "html": "<p>x</p>"}]]},  # html cannot be replaced -> error
    {"calls": [["set_attribute", {"selector": "html", "name": "lang", "value": "en"}]]},
    {"content": "Set the page language."},
]


class TraceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sink = SentrySink()
        cls.model = ScriptedModel(SCRIPT)
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ.update(SENTRY_DSN=cls.sink.dsn, OPENAI_API_KEY="test", OPENAI_BASE_URL=cls.model.base_url)
        from agent import run
        run.ROOT = Path(cls.tmp.name)
        (run.ROOT / "pages").mkdir()
        for p in ("checkout", "newsletter"):
            (run.ROOT / "pages" / f"{p}.html").write_text((ROOT / "pages" / f"{p}.html").read_text())
        run.main(["--label", "test", "--model", "test-model"])
        time.sleep(0.5)
        cls.spans = cls.sink.spans()
        cls.rows = [json.loads(l) for l in (run.ROOT / "runs" / "test.jsonl").read_text().splitlines()]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def by_op(self, op):
        return [s for s in self.spans if s["op"] == op]

    def test_span_tree(self):
        agents = self.by_op("gen_ai.invoke_agent")
        self.assertEqual(len(agents), 2)
        self.assertEqual(len(self.by_op("gen_ai.chat")), 6)
        agent_ids = {a["span_id"] for a in agents}
        for s in self.by_op("gen_ai.chat") + self.by_op("gen_ai.execute_tool"):
            self.assertIn(s["parent"], agent_ids, s["name"])
            self.assertEqual(s["attributes"]["gen_ai.agent.name"], "A11y Fixer")

    def test_chat_spans_carry_model_and_tokens(self):
        for s in self.by_op("gen_ai.chat"):
            a = s["attributes"]
            self.assertEqual(s["name"], "chat test-model")
            self.assertEqual(a["gen_ai.operation.name"], "chat")
            self.assertEqual(a["gen_ai.request.model"], "test-model")
            self.assertGreater(a["gen_ai.usage.input_tokens"], 0)
            self.assertIn("gen_ai.input.messages", a)

    def test_no_double_counted_tokens_on_agent_span(self):
        for s in self.by_op("gen_ai.invoke_agent"):
            self.assertNotIn("gen_ai.usage.input_tokens", s["attributes"])

    def test_one_conversation_across_turns(self):
        ids = {s["attributes"].get("gen_ai.conversation.id") for s in self.spans if s["op"].startswith("gen_ai.")}
        self.assertEqual(len(ids), 1)
        self.assertTrue(next(iter(ids)).startswith("conv_"))

    def test_conversation_title_source(self):
        first = self.by_op("gen_ai.invoke_agent")[0]["attributes"]["gen_ai.input.messages"]
        self.assertEqual(json.loads(first)[0]["role"], "user")

    def test_new_turn_carries_summary_not_tool_traffic(self):
        # Request 4 is the newsletter turn's first model call.
        msgs = self.model.requests[3]["messages"]
        self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant", "user"])
        self.assertEqual(msgs[2]["content"], "Named the remove button.")

    def test_broken_tool_calls_are_errors(self):
        tools = self.by_op("gen_ai.execute_tool")
        failed = [s for s in tools if s["status"] == "error"]
        self.assertEqual(len(failed), 2)
        self.assertTrue(all(s["attributes"]["error.type"] == "ToolError" for s in failed))
        self.assertTrue(any("matched 2 elements" in s["attributes"]["sentry.status.message"] for s in failed))

    def test_run_log_matches_page(self):
        checkout, newsletter = self.rows
        self.assertTrue(checkout["finished"])
        self.assertEqual(checkout["before"] - checkout["after"], 1)
        self.assertEqual(checkout["tool_errors"], 1)
        self.assertFalse(newsletter["finished"])
        self.assertEqual(newsletter["before"] - newsletter["after"], 1)  # html-has-lang fixed


if __name__ == "__main__":
    unittest.main()
