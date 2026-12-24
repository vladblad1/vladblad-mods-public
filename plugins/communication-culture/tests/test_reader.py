"""Offline protocol tests for the optional Codex reader. No account needed."""
import importlib.util
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

sys.dont_write_bytecode = True
FILE = Path(__file__).resolve().parents[1] / "skills/communication-culture/scripts/reader.py"
SPEC = importlib.util.spec_from_file_location("communication_culture_reader", FILE)
reader = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reader)


def event(name, **params):
    return {"method": name, "params": {"threadId": "trial", **params}}


def message(text, phase="final_answer"):
    return event("item/completed", item={"type": "agentMessage", "phase": phase, "text": json.dumps(dict(read_all=True,report=text))})


DONE = event("turn/completed", turn={"status": "completed"})


class ReaderTests(unittest.TestCase):
    def test_utf8_limit_includes_json_envelope(self):
        def encode(text):
            return json.dumps(dict(language="ru", text=text), ensure_ascii=False).encode("utf-8")

        remaining = reader.LIMIT - len(encode(""))
        text = "я" * (remaining // 2) + "x" * (remaining % 2)
        self.assertEqual(len(encode(text)), 64000)
        self.assertEqual(reader.material(encode(text))["text"], text)
        with self.assertRaises(reader.Failed):
            reader.material(encode(text + "x"))

    def test_input(self):
        data = dict(scope="fictional", language="ru", text="Sample")
        self.assertEqual(reader.material(json.dumps(data)), data)
        for extra in (dict(scope="unknown"), dict(language=""), dict(text=""),
                      dict(history=["unrelated"]), dict(file="notes"),
                      dict(path="x"), dict(text="a" * reader.LIMIT)):
            with self.assertRaises(reader.Failed):
                reader.material(json.dumps({**data, **extra}))

    def test_internal_original_reaches_the_reader_once(self):
        originals = {
            "ru": "Ира, до 15:30 проверь счёт № 42 на 18 750 ₽.\nhttps://team.example/invoice/42",
            "en": 'Lee, check “A” by 2 pm. Cost: $1,400. See /Shared/June. Do not pay yet.',
        }
        for language, text in originals.items():
            for scope in (None, "internal", "private", "public", "fictional"):
                item = dict(language=language, text=text)
                if scope is not None:
                    item["scope"] = scope
                data = reader.material(json.dumps(item, ensure_ascii=False).encode())
                self.assertEqual(data["scope"], scope or "internal")
                client = reader.Client(None)
                with patch.object(client, "send") as send, patch.object(
                        client, "events", return_value=[message("ok"), DONE]):
                    self.assertEqual(client.review({"thread": {"id": "trial"}}, data)[0], "ok")
                send.assert_called_once()
                request = send.call_args.args[1]["input"]
                self.assertEqual(len(request), 1)
                quoted = json.dumps(text, ensure_ascii=False)
                self.assertEqual(request[0]["text"].count(quoted), 1)

    def test_permissions(self):
        cfg = reader.settings("/empty", ["demo"])
        self.assertEqual(cfg["config"]["permissions"][reader.PROFILE]["filesystem"], {":root": "none"})
        self.assertFalse(cfg["config"]["mcp_servers"]["demo"]["enabled"])
        self.assertFalse(any(cfg["config"]["features"].values()))
        self.assertTrue(cfg["ephemeral"])
        self.assertEqual(cfg["environments"], [])
        self.assertFalse(cfg["allowProviderModelFallback"])
        self.assertEqual(cfg["selectedCapabilityRoots"], [])
        self.assertEqual(cfg["config"]["project_doc_max_bytes"], 0)
        self.assertFalse(cfg["config"]["skills.include_instructions"])
        self.assertFalse(cfg["config"]["memories.use_memories"])
        self.assertEqual(cfg["config"]["history.persistence"], "none")
        self.assertFalse(cfg["config"]["permissions"][reader.PROFILE]["network"]["enabled"])
        ok = dict(model="gpt-6.2-sol", modelProvider="openai", approvalPolicy="never",
                  activePermissionProfile=dict(id=reader.PROFILE), runtimeWorkspaceRoots=[],
                  sandbox=dict(type="readOnly", networkAccess=False))
        reader.verify(ok)
        for key in ok:
            with self.assertRaises(reader.Failed):
                reader.verify({**ok, key: None})

    def test_only_completed_final(self):
        self.assertEqual(reader.result([message("ok"), DONE], "trial")[0], "ok")
        for items in ([DONE], [message("hello", "commentary"), DONE], [message(" ") , DONE],
                      [message("partial")], [message("x"), event("turn/completed", turn={"status": "failed"})]):
            with self.assertRaises(reader.Failed):
                reader.result(items, "trial")

    def test_missing_phase_or_thread_and_unread_material(self):
        missing = message("ok")
        del missing["params"]["threadId"]
        unread = message("ok")
        unread["params"]["item"]["text"] = json.dumps(dict(read_all=False, report="partial"))
        for invalid in (missing, unread, message("ok", None), message("ok", "other")):
            with self.assertRaises(reader.Failed):
                reader.result([invalid, DONE], "trial")

    def test_reject_actions_and_other_threads(self):
        for kind in ("commandExecution", "mcpToolCall", "collabAgentToolCall", "webSearch", "fileChange"):
            for stage in ("started", "completed"):
                items = [event("item/" + stage, item={"type": kind}), message("ok"), DONE]
                with self.assertRaises(reader.Failed):
                    reader.result(items, "trial")
        with self.assertRaises(reader.Failed):
            reader.result([message("x"), DONE], "different")

    def test_no_api_key_fallback(self):
        client = reader.Client(None)
        for account in [None, {"type": "apiKey"}]:
            with patch.object(client, "send"), patch.object(client, "ask", side_effect=[{}, {"account": account}]) as requests:
                with self.assertRaises(reader.Failed):
                    client.begin("/empty")
                self.assertEqual(requests.call_count, 2)

    def test_no_nested_model_request(self):
        client = reader.Client(None)
        item = dict(scope="fictional", language="en", text="A quoted example with $ and quotes.")
        with patch.object(client, "send") as send, patch.object(client, "events", return_value=[DONE]):
            with self.assertRaises(reader.Failed):
                client.review({"thread": {"id": "trial"}}, item)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0], "turn/start")

    def test_usage(self):
        usage = {"inputTokens": 500, "cachedInputTokens": 256}
        items = [event("thread/tokenUsage/updated", tokenUsage={"total": usage}), message("ok"), DONE]
        self.assertEqual(reader.result(items, "trial"), ("ok", usage))


if __name__ == "__main__":
    unittest.main()
