"""The Mistral client, message conversion and the Gemini -> Mistral chain. No network."""
import io
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest import mock

from compass.agent import providers
from compass.agent.core import Agent
from compass.agent.llm import Gemini, LLMError
from compass.agent.mistral import (Groq, Mistral, is_groq, is_mistral, to_messages, to_parts,
                                   to_tools)
from compass.agent.providers import Chain, make_llm, single
from compass.agent.tools import Tools
from compass.config import TZ
from compass.timetable import Timetable, build
from tests.fixtures import build_zip

TMP = TT = None
NOW = datetime(2026, 12, 21, 7, 55, tzinfo=TZ)


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build(build_zip(TMP / "g.zip"), TMP / "tt.db")
    TT = Timetable(TMP / "tt.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


class TestConversion(unittest.TestCase):
    def test_conversation_to_messages(self):
        contents = [
            {"role": "user", "parts": [{"text": "Alpha to Central?"}]},
            {"role": "model", "parts": [
                {"functionCall": {"name": "plan_trip", "args": {"origin": "Alpha"}},
                 "thoughtSignature": "sig"},
                {"functionCall": {"name": "find_station", "args": {"name": "x"}, "id": "abc123456"}}]},
            {"role": "user", "parts": [
                {"functionResponse": {"name": "plan_trip", "response": {"result": {"ok": 1}}}},
                {"functionResponse": {"name": "find_station", "response": {"result": {}},
                                      "id": "abc123456"}}]},
            {"role": "model", "parts": [{"text": "Take the 8:00."}]},
        ]
        m = to_messages("SYS", contents)
        self.assertEqual([x["role"] for x in m], ["system", "user", "assistant", "tool", "tool",
                                                  "assistant"])
        calls = m[2]["tool_calls"]
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"origin": "Alpha"})
        self.assertEqual(len(calls[0]["id"]), 9)                  # a made-up id, Mistral-style
        self.assertEqual(m[3]["tool_call_id"], calls[0]["id"])    # paired with its call
        self.assertEqual(m[4]["tool_call_id"], "abc123456")
        self.assertEqual(json.loads(m[3]["content"]), {"result": {"ok": 1}})
        self.assertNotIn("sig", json.dumps(m))                    # Gemini-only data dropped

    def test_reply_to_parts(self):
        parts = to_parts({"content": "Checking.", "tool_calls": [
            {"id": "id1234567", "function": {"name": "plan_trip",
                                             "arguments": "{\"origin\": \"Alpha\"}"}},
            {"id": "id7654321", "function": {"name": "x", "arguments": "{not json"}}]})
        self.assertEqual(parts[0], {"text": "Checking."})
        self.assertEqual(parts[1]["functionCall"],
                         {"name": "plan_trip", "args": {"origin": "Alpha"}, "id": "id1234567"})
        self.assertIn("_unreadable_arguments", parts[2]["functionCall"]["args"])

    def test_tools(self):
        t = to_tools(Tools.DECLARATIONS)
        self.assertEqual({x["type"] for x in t}, {"function"})
        self.assertEqual([x["function"]["name"] for x in t], [d["name"] for d in Tools.DECLARATIONS])

    def test_model_names(self):
        self.assertTrue(is_mistral("mistral-small-latest"))
        self.assertTrue(is_mistral("magistral-medium-latest"))
        self.assertFalse(is_mistral("gemini-3.5-flash"))


class FakeFetch:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, method, url, body=None):
        self.requests.append((method, url, json.loads(json.dumps(body)) if body else None))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def message(content="", calls=()):
    return {"choices": [{"message": {"content": content, "tool_calls": [
        {"id": cid, "function": {"name": name, "arguments": json.dumps(args)}}
        for cid, name, args in calls]}}]}


class TestMistral(unittest.TestCase):
    def test_full_question_through_mistral(self):
        fetch = FakeFetch(
            message(calls=[("q1w2e3r4t", "plan_trip", {"origin": "Alpha", "destination": "Central",
                                                       "leave_after": "07:58"})]),
            message("Take the 8:00 from Alpha, arriving 8:20."))
        llm = Mistral("KEY", fetch=fetch)
        a = Agent(Tools(TT, now=lambda: NOW), llm).ask("Alpha to Central?")
        self.assertEqual((a.mode, a.model_calls), ("ai", 2))
        method, url, body = fetch.requests[1]
        self.assertTrue(url.endswith("/chat/completions"))
        self.assertEqual(body["model"], "mistral-small-latest")
        tool_msg = next(m for m in body["messages"] if m["role"] == "tool")
        self.assertEqual(tool_msg["tool_call_id"], "q1w2e3r4t")
        self.assertEqual(body["tool_choice"], "auto")

    def test_errors_never_contain_the_key(self):
        key = "MISTRAL-SECRET-1"
        err = urllib.error.HTTPError("u", 400, "Bad", {}, io.BytesIO(
            json.dumps({"message": f"bad request for {key}"}).encode()))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(LLMError) as ctx:
                Mistral(key).generate("s", [], [])
        self.assertNotIn(key, str(ctx.exception))

    def test_no_api_access_explained_and_skippable(self):
        err = urllib.error.HTTPError("u", 402, "Payment Required", {}, io.BytesIO(
            b'{"message": "You need a subscription to access this API."}'))
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(LLMError) as ctx:
                Mistral("K", sleep=lambda s: None).generate("s", [], [])
        self.assertIn("pay-as-you-go", str(ctx.exception))
        self.assertTrue(ctx.exception.busy)            # a chain moves on to the next provider

    def test_rate_limit_is_busy_and_retried(self):
        naps = []
        fetch = FakeFetch(LLMError("Mistral's free limit is used up", busy=True), message("ok"))
        llm = Mistral("K", fetch=fetch, sleep=naps.append)
        self.assertEqual(llm.generate("s", [], []), [{"text": "ok"}])
        self.assertEqual(naps, [2])

    def test_key_goes_in_the_header_only(self):
        seen = {}
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(message("hi")).encode()
        def fake(req, timeout):
            seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
            seen["body"] = req.data.decode()
            return Resp()
        with mock.patch("urllib.request.urlopen", side_effect=fake):
            Mistral("KEY9").generate("s", [{"role": "user", "parts": [{"text": "hi"}]}], [])
        self.assertEqual(seen["auth"], "Bearer KEY9")
        self.assertNotIn("KEY9", seen["url"] + seen["body"])

    def test_no_key(self):
        with self.assertRaises(LLMError):
            Mistral("")


class TestGroq(unittest.TestCase):
    def test_request_shape(self):
        fetch = FakeFetch(message("ready"))
        llm = Groq("gsk_KEY", fetch=fetch)
        self.assertEqual(llm.generate("s", [{"role": "user", "parts": [{"text": "hi"}]}],
                                      Tools.DECLARATIONS), [{"text": "ready"}])
        method, url, body = fetch.requests[0]
        self.assertEqual(url, "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(body["model"], "openai/gpt-oss-120b")
        self.assertEqual(body["reasoning_effort"], "low")
        self.assertEqual(len(body["tools"]), len(Tools.DECLARATIONS))

    def test_rate_limit_waits_longer(self):
        naps = []
        fetch = FakeFetch(LLMError("busy", busy=True), LLMError("busy", busy=True), message("ok"))
        self.assertEqual(Groq("K", fetch=fetch, sleep=naps.append).generate("s", [], []),
                         [{"text": "ok"}])
        self.assertEqual(naps, [10, 30])

    def test_tool_results_sent_compactly(self):
        contents = [{"role": "model", "parts": [{"functionCall": {"name": "x", "args": {}}}]},
                    {"role": "user", "parts": [{"functionResponse": {
                        "name": "x", "response": {"result": {"a": 1, "b": [1, 2]}}}}]}]
        tool = [m for m in to_messages("", contents) if m["role"] == "tool"][0]
        self.assertEqual(tool["content"], '{"result":{"a":1,"b":[1,2]}}')

    def test_optional_settings_may_be_null(self):
        tools = {t["function"]["name"]: t["function"]["parameters"]
                 for t in to_tools(Tools.DECLARATIONS)}
        dep = tools["next_departures"]["properties"]
        self.assertEqual(dep["station"]["type"], "string")          # required: unchanged
        self.assertEqual(dep["after"]["type"], ["string", "null"])
        self.assertEqual(Tools.DECLARATIONS[2]["parameters"]["properties"]["after"]["type"],
                         "string")                                   # Gemini's copy untouched

    def test_a_malformed_tool_call_is_retried_once(self):
        bad = LLMError("bad call", retry=True)
        fetch = FakeFetch(bad, message("ok"))
        self.assertEqual(Groq("K", fetch=fetch, sleep=lambda s: None).generate("s", [], []),
                         [{"text": "ok"}])
        with self.assertRaises(LLMError):
            Groq("K", fetch=FakeFetch(bad, bad), sleep=lambda s: None).generate("s", [], [])

    def test_limits_from_headers(self):
        llm = Groq("K")
        llm._note_limits({"x-ratelimit-remaining-requests": "812",
                          "x-ratelimit-limit-requests": "1000",
                          "x-ratelimit-reset-requests": "2h13m", "Content-Type": "x"})
        self.assertEqual(llm.limits_text(),
                         "requests left today: 812 of 1000 (resets in 2h13m)")

    def test_used_up_says_when_to_retry(self):
        def used_up(*args, **kwargs):
            raise urllib.error.HTTPError(
                "u", 429, "Too Many Requests", {"retry-after": "7266"},
                io.BytesIO(b'{"error": {"message": "Rate limit reached on tokens per day '
                           b'(TPD)"}}'))
        with mock.patch("urllib.request.urlopen", side_effect=used_up):
            with self.assertRaises(LLMError) as ctx:
                Groq("K", sleep=lambda s: None).generate("s", [], [])
        self.assertIn("daily limit", str(ctx.exception))
        self.assertIn("2 h 1 min", str(ctx.exception))
        self.assertTrue(ctx.exception.busy)

    def test_used_up_moves_on_without_waiting(self):
        calls, naps = [], []
        def used_up(*args, **kwargs):
            calls.append(1)
            raise urllib.error.HTTPError(
                "u", 429, "Too Many Requests", {"retry-after": "840"},
                io.BytesIO(b'{"error": {"message": "Rate limit reached on requests per day '
                           b'(RPD)"}}'))
        with mock.patch("urllib.request.urlopen", side_effect=used_up):
            with self.assertRaises(LLMError) as ctx:
                Groq("K", sleep=naps.append).generate("s", [], [])
        self.assertEqual((len(calls), naps), (1, []))     # no 10 s + 30 s of retries
        self.assertTrue(ctx.exception.move_on)

    def test_a_short_wait_is_still_retried(self):
        calls, naps = [], []
        def brief(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    "u", 429, "Too Many Requests", {"retry-after": "4"},
                    io.BytesIO(b'{"error": {"message": "Rate limit reached on tokens per '
                               b'minute (TPM)"}}'))
            return io.BytesIO(b'{"choices": [{"message": {"content": "ok"}}]}')
        with mock.patch("urllib.request.urlopen", side_effect=brief):
            Groq("K", sleep=naps.append).generate("s", [], [])
        self.assertEqual((len(calls), naps), (2, [Groq.RETRY_PAUSES[0]]))

    def test_names(self):
        self.assertTrue(is_groq("openai/gpt-oss-120b"))
        self.assertTrue(is_groq("qwen/qwen3.8-27b"))
        self.assertFalse(is_groq("gemini-3.5-flash"))
        with self.assertRaises(LLMError) as ctx:
            Groq("")
        self.assertIn("setkey groq", str(ctx.exception))


class Stub:
    def __init__(self, name, result):
        self.model, self.result, self.calls = name, result, 0

    def generate(self, *a, **k):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class TestChain(unittest.TestCase):
    def test_busy_gemini_hands_over_to_mistral_and_stays(self):
        gemini = Stub("gemini-3.5-flash", LLMError("Gemini is overloaded right now", busy=True))
        mistral = Stub("mistral-small-latest", [{"text": "ok"}])
        chain = Chain([gemini, mistral])
        self.assertEqual(chain.generate("s", [], []), [{"text": "ok"}])
        self.assertEqual((chain.model, chain.switched), ("mistral-small-latest", ["gemini-3.5-flash"]))
        chain.generate("s", [], [])
        self.assertEqual((gemini.calls, mistral.calls), (1, 2))     # no retrying a busy model

    def test_goes_back_to_the_first_after_a_while(self):
        now = [0.0]
        first = Stub("groq", LLMError("busy", busy=True))
        second = Stub("gemini", [{"text": "ok"}])
        chain = Chain([first, second], clock=lambda: now[0])
        chain.generate("s", [], [])
        self.assertEqual(chain.active, 1)
        first.result = [{"text": "back"}]
        now[0] = 300
        chain.generate("s", [], [])
        self.assertEqual(first.calls, 1)                 # still with the backup
        now[0] = 700
        self.assertEqual(chain.generate("s", [], []), [{"text": "back"}])
        self.assertEqual(chain.active, 0)

    def test_real_errors_are_not_hidden(self):
        chain = Chain([Stub("g", LLMError("Gemini refused the key")), Stub("m", [{"text": "ok"}])])
        with self.assertRaises(LLMError):
            chain.generate("s", [], [])

    def test_all_busy(self):
        busy = LLMError("busy", busy=True)
        with self.assertRaises(LLMError):
            Chain([Stub("g", busy), Stub("m", busy)]).generate("s", [], [])


class TestChoosing(unittest.TestCase):
    def keys(self, **keys):
        return mock.patch.object(providers, "secret", side_effect=lambda name: keys.get(name))

    def test_model_name_picks_the_provider(self):
        with self.keys(GEMINI_API_KEY="g", MISTRAL_API_KEY="m", GROQ_API_KEY="q"):
            self.assertIsInstance(single("mistral-small-latest"), Mistral)
            self.assertIsInstance(single("gemini-3.5-flash"), Gemini)
            self.assertIsInstance(single("openai/gpt-oss-20b"), Groq)
            self.assertEqual(single("mistral").model, "mistral-small-latest")
            self.assertEqual(single("groq").model, "openai/gpt-oss-120b")
            with mock.patch.dict(os.environ, {"GROQ_MODEL": "qwen/qwen3.8-27b"}):
                self.assertEqual(single("groq").model, "qwen/qwen3.8-27b")

    def test_default_chain_is_groq_then_gemini(self):
        # A Mistral key alone doesn't add Mistral: its free plan has no API access.
        with self.keys(GEMINI_API_KEY="g", MISTRAL_API_KEY="m", GROQ_API_KEY="q"), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("COMPASS_AI", None)
            llm = make_llm()
        self.assertIsInstance(llm, Chain)
        self.assertEqual([c.provider for c in llm.clients], ["groq", "gemini"])
        self.assertEqual((llm.clients[0].RETRIES, llm.clients[0].MAX_SWITCHES), (0, 0))

    def test_order_and_single_key(self):
        with self.keys(GEMINI_API_KEY="g", MISTRAL_API_KEY="m"), \
                mock.patch.dict(os.environ, {"COMPASS_AI": "mistral,gemini"}):
            self.assertEqual([c.provider for c in make_llm().clients], ["mistral", "gemini"])
        with self.keys(GROQ_API_KEY="q"), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("COMPASS_AI", None)
            self.assertIsInstance(make_llm(), Groq)
        with self.keys():
            self.assertIsNone(make_llm())


if __name__ == "__main__":
    unittest.main()
