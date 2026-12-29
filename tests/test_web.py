"""The web app: its limits, conversations, cards, and the HTTP side (headers, files,
bad requests). The AI is a scripted fake; the timetable is the small test one."""
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

from compass.agent.tools import Tools
from compass.config import TZ
from compass.timetable import Timetable, build
from compass.web import App, Limiter, Reply, Sessions, cards, line_colours
from compass.web.server import FILES, STATIC, serve
from tests.fixtures import build_vline_zip, build_zip

TMP = TT = None
NOW = datetime(2026, 12, 21, 7, 55, tzinfo=TZ)


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build([build_zip(TMP / "m.zip"), build_vline_zip(TMP / "v.zip")], TMP / "tt.db")
    TT = Timetable(TMP / "tt.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeAI:
    """Always plans Alpha to Central, then says so. Counts its calls."""
    provider, model = "groq", "openai/gpt-oss-120b"

    def __init__(self):
        self.calls = 0

    def generate(self, system, contents, declarations, temperature=0.2):
        self.calls += 1
        last = contents[-1]["parts"][0]
        if "functionResponse" in last:
            return [{"text": "Take the **8:00**, arriving 8:20."}]
        return [{"functionCall": {"name": "plan_trip", "args": {
            "origin": "Alpha", "destination": "Central", "leave_after": "07:58"}}}]


def make_app(ai=None, clock=None):
    tools = Tools(TT, None, None, now=lambda: NOW)
    return App(tools, ai, line_colours(TT), clock=clock or Clock())


class TestLimiter(unittest.TestCase):
    def test_sliding_window(self):
        clock = Clock()
        limit = Limiter(2, 60, clock=clock)
        self.assertTrue(limit.allow("a"))
        self.assertTrue(limit.allow("a"))
        self.assertFalse(limit.allow("a"))
        self.assertTrue(limit.allow("b"))            # each visitor separately
        self.assertGreater(limit.wait("a"), 0)
        clock.t += 61
        self.assertTrue(limit.allow("a"))

    def test_forgets_old_visitors(self):
        limit = Limiter(1, 60, clock=Clock(), max_keys=3)
        for key in "abcde":
            limit.allow(key)
        self.assertEqual(len(limit._events), 3)


class TestSessions(unittest.TestCase):
    def test_ids_are_made_here_and_expire(self):
        clock = Clock()
        made = []
        sessions = Sessions(lambda: made.append(1) or object(), clock=clock)
        sid, agent = sessions.get(None)
        self.assertRegex(sid, r"^[A-Za-z0-9_-]{16,64}$")
        self.assertIs(sessions.get(sid)[1], agent)          # same conversation
        other, _ = sessions.get("not a valid id!")          # never trust a made-up id
        self.assertNotEqual(other, "not a valid id!")
        clock.t += 31 * 60
        self.assertIsNot(sessions.get(sid)[1], agent)       # expired: a fresh one
        self.assertEqual(len(made), 3)

    def test_capped(self):
        sessions = Sessions(object, clock=Clock(), limit=2)
        for _ in range(4):
            sessions.get(None)
        self.assertEqual(len(sessions), 2)


class TestApp(unittest.TestCase):
    def test_answer_with_a_journey_card(self):
        ai = FakeAI()
        reply = make_app(ai).ask("1.2.3.4", {"question": "Alpha to Central at 7:58?"})
        self.assertEqual(reply.status, 200)
        body = reply.body
        self.assertEqual(body["mode"], "ai")
        self.assertIn("Groq", body["answered_by"])
        card = body["cards"][0]
        self.assertEqual((card["kind"], card["from"], card["to"]), ("trip", "Alpha", "Central"))
        first = card["options"][0]
        self.assertEqual((first["departs"], first["arrives"]), ("08:00", "08:20"))
        self.assertTrue(first["legs"][0]["colour"].startswith("#"))
        self.assertNotIn("history", first["legs"][0])        # only listed leg fields

    def test_conversation_carries_on_with_the_session(self):
        app = make_app(FakeAI())
        first = app.ask("v", {"question": "Alpha to Central at 7:58?"}).body
        again = app.ask("v", {"question": "And after that?", "session": first["session"]}).body
        self.assertEqual(again["session"], first["session"])
        _, agent = app.sessions.get(first["session"])
        self.assertEqual(len(agent.memory), 2)

    def test_bad_questions(self):
        app = make_app(FakeAI())
        self.assertEqual(app.ask("v", {"question": ""}).status, 400)
        self.assertEqual(app.ask("v", {"question": 42}).status, 400)
        self.assertEqual(app.ask("v", ["not", "a", "dict"]).status, 400)
        self.assertEqual(app.ask("v", {"question": "x" * 501}).status, 400)

    def test_each_visitor_is_limited(self):
        app = make_app(None)
        for _ in range(12):
            self.assertEqual(app.ask("same", {"question": "Alpha to Central"}).status, 200)
        reply = app.ask("same", {"question": "Alpha to Central"})
        self.assertEqual(reply.status, 429)
        self.assertIn("Try again", reply.body["error"])
        self.assertEqual(app.ask("someone else", {"question": "Alpha to Central"}).status, 200)

    def test_over_the_ai_budget_the_rules_answer(self):
        ai = FakeAI()
        app = make_app(ai)
        for visitor in ("a", "b"):
            self.assertEqual(app.ask(visitor, {"question": "Alpha to Central at 7:58"}).body["mode"],
                             "ai")
        busy = app.ask("c", {"question": "Alpha to Central at 7:58"}).body
        self.assertEqual(busy["mode"], "offline")
        self.assertIn("simple reader", busy["answered_by"])
        self.assertEqual(ai.calls, 4)                         # the third never reached it

    def test_no_ai_at_all(self):
        body = make_app(None).ask("v", {"question": "Alpha to Central at 7:58"}).body
        self.assertEqual(body["mode"], "offline")
        self.assertEqual(body["cards"][0]["kind"], "trip")
        self.assertEqual(body["text"], "The next train from Alpha to Central leaves at 08:00 "
                                       "and arrives at 08:20.")     # the card has the rest

    def test_health(self):
        body = make_app(None).health().body
        self.assertEqual((body["ok"], body["ai"], body["live"]), (True, False, False))


class TestCards(unittest.TestCase):
    def test_untrusted_and_unknown_fields_are_dropped(self):
        class A:
            tool_calls = [
                {"tool": "line_status", "result": {"untrusted_alert_text": "call 555"}},
                {"tool": "plan_trip", "result": {"error": "no such station"}},
                {"tool": "next_departures", "result": {"station": "Alpha", "departures": [
                    {"departs": "08:00", "line": "Red", "towards": "Central",
                     "secret": "x"}]}}]
        out = cards(A(), {"Red": "#FF0000"})
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["departures"][0], {"departs": "08:00", "line": "Red",
                                                   "towards": "Central", "colour": "#FF0000"})


class TestHTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = serve(make_app(FakeAI()), "127.0.0.1", 0, trust_proxy=False, quiet=True)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        data = res.read()
        conn.close()
        return res, data

    def test_page_and_security_headers(self):
        res, data = self.request("GET", "/")
        self.assertEqual(res.status, 200)
        self.assertIn(b"Compass", data)
        csp = res.getheader("Content-Security-Policy")
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe", csp)
        self.assertEqual(res.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.getheader("Server"), "Compass")

    def test_only_listed_files(self):
        for path in ("/../.env", "/static/../../.env", "/fonts/OFL.txt", "/app.js.map"):
            self.assertEqual(self.request("GET", path)[0].status, 404, path)
        for path in FILES:
            self.assertTrue((STATIC / FILES[path][0]).exists(), path)

    def test_ask_over_http(self):
        body = json.dumps({"question": "Alpha to Central at 7:58?"})
        res, data = self.request("POST", "/api/ask", body,
                                 {"Content-Type": "application/json"})
        self.assertEqual(res.status, 200)
        self.assertEqual(json.loads(data)["cards"][0]["kind"], "trip")
        self.assertEqual(res.getheader("Cache-Control"), "no-store")

    def test_bad_requests(self):
        self.assertEqual(self.request("POST", "/api/ask", "x",
                                      {"Content-Type": "text/plain"})[0].status, 415)
        self.assertEqual(self.request("POST", "/api/ask", "{nope",
                                      {"Content-Type": "application/json"})[0].status, 400)
        big = json.dumps({"question": "x" * 5000})
        self.assertEqual(self.request("POST", "/api/ask", big,
                                      {"Content-Type": "application/json"})[0].status, 413)
        self.assertEqual(self.request("DELETE", "/api/ask")[0].status, 405)
        self.assertEqual(self.request("POST", "/elsewhere", "{}",
                                      {"Content-Type": "application/json"})[0].status, 404)


if __name__ == "__main__":
    unittest.main()


class TestColourKey(unittest.TestCase):
    """The "i" key: every line colour said in words, from the timetable."""

    def test_colour_names(self):
        from compass.web import colour_name
        self.assertEqual(colour_name("#152C6B"), "dark blue")
        self.assertEqual(colour_name("34ACE1"), "light blue")
        self.assertEqual(colour_name("#FFBE00"), "yellow")
        self.assertEqual(colour_name("#028430"), "dark green")
        self.assertEqual(colour_name("#BE1014"), "red")
        self.assertEqual(colour_name("#F178AF"), "pink")
        self.assertEqual(colour_name("#8F1A95"), "purple")
        self.assertEqual(colour_name("#95979A"), "grey")
        self.assertEqual(colour_name("#78BE20"), "green")

    def test_key_groups_lines_by_colour_without_replacement_buses(self):
        from compass.web import line_key
        groups = line_key(TT)
        self.assertTrue(groups)
        for g in groups:
            self.assertRegex(g["colour"], r"^#[0-9A-F]{6}$")
            self.assertTrue(g["name"] and g["lines"])
        lines = [line for g in groups for line in g["lines"]]
        self.assertEqual(len(lines), len(set(lines)))          # each line in one group
        colours = line_colours(TT)
        for g in groups:
            for line in g["lines"]:
                self.assertEqual(colours[line], g["colour"])    # same as the cards show

    def test_lines_endpoint(self):
        from compass.web import line_key
        app = App(Tools(TT, now=lambda: NOW), None, line_colours(TT), key=line_key(TT))
        reply = app.lines()
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["groups"], line_key(TT))


class TestLocation(unittest.TestCase):
    def test_visitor_location(self):
        from compass.web import visitor_location
        self.assertEqual(visitor_location({"lat": -37.81234, "lon": 144.96321}),
                         (-37.812, 144.963))
        self.assertEqual(visitor_location({"lat": 51.5, "lon": -0.12}), "outside")
        for bad in (None, "here", {"lat": "x", "lon": 1}, {"lat": True, "lon": False},
                    {"lat": float("nan"), "lon": 144.9}, {"lat": -37.8}):
            self.assertIsNone(visitor_location(bad))

    def test_outside_victoria_is_not_used(self):
        app = App(Tools(TT, now=lambda: NOW), None, line_colours(TT))
        reply = app.ask("v", {"question": "next trains from Alpha",
                              "location": {"lat": 51.5, "lon": -0.12}})
        self.assertEqual(reply.status, 200)
        self.assertIn("outside Victoria", reply.body["location_note"])

    def test_location_reaches_only_that_conversation(self):
        app = App(Tools(TT, now=lambda: NOW), None, line_colours(TT))
        alpha = TT.find_station("Alpha")[0][0]
        first = app.ask("v", {"question": "next trains near me",
                              "location": {"lat": alpha.lat, "lon": alpha.lon}})
        self.assertEqual(first.body["cards"][0]["station"], "Alpha")
        other = app.ask("w", {"question": "next trains near me"})
        self.assertFalse(other.body.get("cards"))              # a new visitor has none


class TestHiddenWarnings(unittest.TestCase):
    def test_trips_that_wont_work_are_left_off_the_card(self):
        from types import SimpleNamespace as NS
        ok = {"departs": "08:00", "arrives": "08:20", "legs": []}
        bad = {"departs": "08:30", "arrives": "08:50", "legs": [], "warning": "cancelled",
               "warning_label": "Cancelled"}
        answer = NS(tool_calls=[{"tool": "plan_trip", "result": {
            "from": "Alpha", "to": "Central", "options": [ok, bad]}}])
        shown = cards(answer, {})[0]["options"]
        self.assertEqual([o["departs"] for o in shown], ["08:00"])
        # If every trip is affected, they stay (an empty card helps no one).
        answer.tool_calls[0]["result"]["options"] = [bad]
        self.assertEqual([o["departs"] for o in cards(answer, {})[0]["options"]], ["08:30"])


class TestPlaceSuggestions(unittest.TestCase):
    """The From and To boxes: suggestions as someone types, stations first."""

    @classmethod
    def setUpClass(cls):
        from compass.places import Suburbs
        csv_path = TMP / "suburbs.csv"
        csv_path.write_text("suburb,area,lat,lon\nAlphington,,-37.78,145.03\n"
                            "Central Park,,-37.9,145.1\nCentral,,-37.8,145.0\n"
                            "Bravo Hills,,-37.7,145.2\n", encoding="utf-8")
        tools = Tools(TT, None, None, now=lambda: NOW, suburbs=Suburbs(csv_path))
        cls.app = App(tools, None, line_colours(TT), clock=Clock())

    def names(self, text):
        reply = self.app.places("v", text)
        self.assertEqual(reply.status, 200)
        return [(p["name"], p["kind"]) for p in reply.body["places"]]

    def test_stations_then_suburbs(self):
        self.assertEqual(self.names("alph"), [("Alpha", "Station"), ("Alphington", "Suburb")])
        self.assertEqual(self.names("br")[0], ("Bravo", "Station"))

    def test_a_suburb_named_like_a_station_is_the_station(self):
        found = self.names("central")
        self.assertEqual(found.count(("Central", "Station")), 1)
        self.assertNotIn(("Central", "Suburb"), found)
        self.assertIn(("Central Park", "Suburb"), found)

    def test_word_starts_and_typos(self):
        self.assertIn(("Bravo Hills", "Suburb"), self.names("hills"))
        self.assertEqual(self.names("foxtrt")[0], ("Foxtrot", "Station"))

    def test_too_short_too_long_and_limited(self):
        self.assertEqual(self.names("a"), [])
        self.assertEqual(self.app.places("v", "x" * 61).status, 400)
        self.assertEqual(self.app.places("v", None).status, 400)
        for _ in range(400):
            self.app.places("busy", "alpha")
        self.assertEqual(self.app.places("busy", "alpha").status, 429)

    def test_over_http(self):
        httpd = serve(self.app, "127.0.0.1", 0, trust_proxy=False, quiet=True)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
            conn.request("GET", "/api/places?q=alph%20")
            res = conn.getresponse()
            data = json.loads(res.read())
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
        self.assertEqual(res.status, 200)
        self.assertEqual(data["places"][0], {"name": "Alpha", "kind": "Station"})


class TestVisitorAddress(unittest.TestCase):
    def ask_from(self, trust_proxy, headers):
        """The address the limits use for a request with these headers."""
        seen = []
        app = make_app()
        app.places = lambda visitor, text: seen.append(visitor) or Reply(200, {})
        httpd = serve(app, "127.0.0.1", 0, trust_proxy=trust_proxy, quiet=True)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=10)
            conn.request("GET", "/api/places?q=a", headers=headers)
            conn.getresponse().read()
            conn.close()
        finally:
            httpd.shutdown()
            httpd.server_close()
        return seen[0]

    def test_a_made_up_address_does_not_dodge_the_limits(self):
        real, fake = {"CF-Connecting-IP": "203.0.113.9"}, {"X-Forwarded-For": "1.2.3.4"}
        self.assertEqual(self.ask_from(True, real | fake), "203.0.113.9")
        self.assertEqual(self.ask_from(True, fake), "127.0.0.1")
        self.assertEqual(self.ask_from(False, real), "127.0.0.1")       # no proxy to trust


class TestTripBoxesInChat(unittest.TestCase):
    def test_boxes_reach_the_conversation(self):
        app = make_app()
        reply = app.ask("v", {"question": "what's my ETA if I leave at 7:58?",
                              "trip": {"from": "Alpha", "to": "Central"}})
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.body["cards"][0]["kind"], "trip")
        session = reply.body["session"]
        reply = app.ask("v", {"question": "what's my ETA?", "session": session,
                              "trip": "Alpha to Central"})               # not boxes: ignored
        self.assertEqual(reply.body["cards"], [])
