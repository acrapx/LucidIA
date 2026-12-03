# Mistral Vibe as a harness: its session store read pass by pass (clients/vibe/log.py), its entries as events
# (parsers/harness/vibe.py), its requests joined to their session (clients/vibe/wire.py), through the Mistral parser.
# The fixture (tests/fixtures/vibe/) is a real session of Vibe 3.1.3 and its requests, made on 2026-11-18 against a
# local stand-in for Mistral's API (no paid call): two turns, each reading a file under a folder with its own AGENTS.md,
# a session_start hook adding context and a post_tool hook. Paths and user name replaced; the journal of the first
# turn was already gone (Vibe keeps the last two segments), the second turn's is there.
# Run: .venv/bin/python -m unittest discover -s tests
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mitmproxy.http import Headers
from mitmproxy.test import tflow, tutils

from lucidia import clients
from lucidia.analysis.attribution import UA
from lucidia.capture.harness.collector import collect_client
from lucidia.clients.vibe import log, wire
from lucidia.clients.vibe.connect import CONNECTOR
from lucidia.clients.vibe.scan import scan
from lucidia.core import connect
from lucidia.parsers.harness.vibe import VibeParser
from lucidia.parsers.llm.mistral import MistralParser
from lucidia.storage import db, repository

FIXTURE = Path(__file__).parent / "fixtures" / "vibe"
SID = "97807eaf-fb50-ee2b-9bdc-b10d0994838d"
PARSER = VibeParser()


class Home(unittest.TestCase):
    """A copy of the fixture's Vibe home, VIBE_HOME pointing at it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "vibe"
        shutil.copytree(FIXTURE / "home", self.home)
        self.folder = self.home / "logs" / "session" / "unified" / SID
        patcher = mock.patch.dict(os.environ, {"VIBE_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cursors: dict[str, int] = {}

    def read(self) -> list[dict]:
        """One pass of the collector over the session: its new entries."""
        out = []
        for key, cursor, entries in log.read_log(self.folder / "meta.json", None, lambda k: self.cursors.get(k, 0)):
            self.cursors[key] = cursor
            out += entries
        return out

    def events(self, entries: list[dict]) -> list:
        return [e for entry in entries for e in PARSER.parse(entry, str(self.folder))]


#### [the store, read] ####
class ReadTest(Home):
    def test_the_two_turns(self):
        entries = self.read()
        events = self.events(entries)
        kinds = [(e.event, e.name) for e in events]
        self.assertEqual(kinds[:2], [("session", "start"), ("prompt", "user")])
        self.assertEqual([e.name for e in events if e.event == "prompt"], ["user", "user"])
        self.assertEqual(sum(1 for e in events if e.event == "tool_call"), 2)
        self.assertEqual(sum(1 for e in events if e.event == "tool_result"), 2)
        self.assertEqual({e.session_id for e in events}, {SID})
        self.assertEqual(len({e.raw_ref for e in events}), len(events))
        start = next(e for e in events if e.name == "start")
        self.assertEqual(start.detail["agent"], "auto-approve")
        self.assertEqual(start.detail["model_name"], "mistral-medium-3-5")

    def test_one_reply_one_entry(self):
        """The reasoning, the tool call and its result of one model call are one entry: they join the same call."""
        events = self.events(self.read())
        reasoning = next(e for e in events if e.name == "thinking")
        call = next(e for e in events if e.event == "tool_call")
        result = next(e for e in events if e.event == "tool_result" and e.tool_use_id == call.tool_use_id)
        entry = {e.raw_ref.rsplit("#", 1)[0] for e in (reasoning, call, result)}
        self.assertEqual(len(entry), 1)
        self.assertEqual(call.name, "file_system.read_file")
        self.assertTrue(result.ok)

    def test_what_the_model_got_of_the_tool(self):
        """Vibe sends the <vibe_warning> block with the folder's AGENTS.md as the whole result: the tool's own text is
        empty, the block is an injection of its own, naming the file."""
        entries = self.read()
        reply = next(e for e in entries if e["kind"] == "reply" and any(p.get("type") == "effect" for p in e["parts"]))
        names = [(e.event, e.name) for e in PARSER.parse(reply, "x")]
        self.assertIn(("injection", "agents_md"), names)
        texts = PARSER.texts(reply)
        self.assertEqual(texts[names.index(("tool_result", "file_system.read_file"))], "")
        injection = next(e for e in PARSER.parse(reply, "x") if e.name == "agents_md")
        self.assertTrue(injection.paths[0].endswith("lab/work/sub/AGENTS.md"))
        self.assertIn("Always answer in French", texts[names.index(("injection", "agents_md"))])

    def test_what_only_the_journal_holds(self):
        """The second turn's journal is still there: its calls' usage, the context the session_start hook added to the
        message, the post_tool hook's run, and that the message was typed."""
        events = self.events(self.read())
        usage = [e.detail["usage"] for e in events if e.detail.get("usage")]
        self.assertEqual(len(usage), 2)
        self.assertEqual((usage[0]["input_tokens"], usage[0]["cached_input_tokens"]), (1234, 1024))
        context = [e for e in events if e.name == "hook_context"]
        self.assertEqual(len(context), 1)
        self.assertEqual(PARSER.texts(next(x for x in self.read_all() if x["kind"] == "added")), ["Lab context line"])
        hooks = [e for e in events if e.event == "hook"]
        self.assertEqual([(h.name, h.detail["hooks"]) for h in hooks], [("post_tool", ["log-tools"])])
        prompts = [x for x in self.read_all() if x["kind"] == "entry" and x.get("role") == "user"]
        self.assertEqual([PARSER.started_by(p) for p in prompts], [None, "person"])  # the first turn's journal is gone

    def read_all(self) -> list[dict]:
        self.cursors.clear()
        return self.read()

    def test_a_second_pass_gives_nothing(self):
        self.read()
        self.assertEqual(self.read(), [])

    def test_without_its_journal(self):
        """Read late (the journal deleted): the same history, the parts of a reply still together."""
        shutil.rmtree(self.folder / "journal")
        events = self.events(self.read())
        self.assertEqual(sum(1 for e in events if e.event == "tool_call"), 2)
        call = next(e for e in events if e.event == "tool_call")
        reasoning = next(e for e in events if e.name == "thinking")
        self.assertEqual(call.raw_ref.rsplit("#", 1)[0], reasoning.raw_ref.rsplit("#", 1)[0])
        self.assertFalse([e for e in events if e.detail.get("usage")])

    def test_facts(self):
        start = next(x for x in self.read() if x["kind"] == "session")
        self.assertEqual(PARSER.facts(start)["workdir"], "/home/user/lab/work")


#### [live: a turn in progress] ####
class LiveTest(Home):
    """A third turn written after the checkpoint (sequence > 54): read as it goes, a tool still running waits."""
    TURN, CALL, TOOL, ANSWER = "turn-live", "11111111-2222-3333-4444-555555555555", "tool-action", \
        "66666666-7777-8888-9999-000000000000"

    def write(self, *ops_by_record):
        segment = self.folder / "journal" / "0000000000000055.jsonl"
        lines = segment.read_text().splitlines() if segment.stat().st_size else []
        seq = 55 + len(lines)
        for ops in ops_by_record:
            lines.append(json.dumps({"sequence": seq, "type": "projection_delta", "payload": {"delta": ops}}))
            seq += 1
        segment.write_text("\n".join(lines) + "\n")

    def entry(self, kind, eid, at, **fields):
        return {"type": kind, "id": eid, "turnId": self.TURN, "sessionId": SID, "createdAt": at, "updatedAt": at,
                "generationStatus": "completed", **fields}

    def envelope(self, status):
        return {"op": "set_envelope", "state": {"latestTurn": {"id": self.TURN, "status": status}}}

    def test_a_running_tool_waits(self):
        self.read()
        effect = self.entry("effect", f"effect-{self.TOOL}", 1794999000100, toolCallId="call-x",
                            detail={"kind": "tool", "toolName": "file_system.bash", "input": {"command": "ls"}},
                            generationStatus="in_progress", state={"status": "running", "outputText": ""})
        self.write([{"op": "append_entry", "entry": self.entry("message", "user-turn-live-1", 1794999000000, role="user",
                                                               source="turn_start", content=[{"type": "text", "text": "list"}])},
                    self.envelope("running")],
                   [{"op": "append_entry", "entry": self.entry("reasoning", f"reasoning-{self.CALL}-0", 1794999000090,
                                                               text="let me look")}],
                   [{"op": "append_entry", "entry": effect}])
        first = self.events(self.read())
        self.assertEqual([(e.event, e.name) for e in first], [("prompt", "user")])  # the reply waits for its tool
        done = {**effect, "generationStatus": "completed",
                "state": {"status": "completed", "display": {"success": True},
                          "output": {"content": [], "structured_content": {"stdout": "a b"}}}}
        self.write([{"op": "replace_entry", "id": effect["id"], "entry": done}],
                   [{"op": "append_entry", "entry": self.entry("message", f"assistant-{self.ANSWER}", 1794999000300,
                                                               role="assistant", content=[{"type": "text", "text": "a, b"}])},
                    self.envelope("completed")])
        second = self.events(self.read())
        self.assertEqual([(e.event, e.name) for e in second],
                         [("model_turn", "thinking"), ("tool_call", "file_system.bash"), ("tool_result", "file_system.bash"),
                          ("model_turn", "text")])
        result = second[2]
        self.assertEqual(result.chars, len('{"stdout":"a b"}'))  # no text block: the structured content is what is sent
        self.assertEqual(self.read(), [])


#### [grouping without the journal] ####
class GroupTest(unittest.TestCase):
    def entry(self, kind, eid, at, turn="t1"):
        return {"type": kind, "id": eid, "turnId": turn, "createdAt": at, "generationStatus": "completed"}

    def test_parallel_and_sequential_tool_runs(self):
        a = "aaaaaaaa-0000-0000-0000-000000000000"
        history = [self.entry("message", "user-turn-1", 0), self.entry("reasoning", f"reasoning-{a}-0", 10),
                   self.entry("effect", "effect-1", 20), self.entry("effect", "effect-2", 25),  # the same reply: together
                   self.entry("effect", "effect-3", 900)]  # later, after another call that said nothing: its own
        units = log.group(history, {})
        self.assertEqual([[e["id"] for e in u] for u in units],
                         [["user-turn-1"], [f"reasoning-{a}-0", "effect-1", "effect-2"], ["effect-3"]])

    def test_the_journal_decides(self):
        a, b = "aaaaaaaa-0000-0000-0000-000000000000", "bbbbbbbb-0000-0000-0000-000000000000"
        history = [self.entry("reasoning", f"reasoning-{a}-0", 10), {**self.entry("effect", "effect-1", 20), "toolCallId": "x"},
                   {**self.entry("effect", "effect-2", 21), "toolCallId": "y"}]
        units = log.group(history, {"x": a, "y": b})
        self.assertEqual([len(u) for u in units], [2, 1])


#### [requests] ####
def requests() -> list[dict]:
    return [json.loads(line) for line in (FIXTURE / "requests.jsonl").read_text().splitlines()]


class WireTest(Home):
    def test_its_requests_name_their_session(self):
        found = [wire.wire_fields(r["path"], {k.lower(): v for k, v in r["headers"].items()}, r["body"], {}) for r in requests()]
        self.assertEqual({f["session_id"] for f in found}, {SID})
        self.assertEqual({f["session_source"] for f in found}, {"body"})
        self.assertEqual({f["request_class"] for f in found}, {"main"})  # main_call and secondary_call
        self.assertEqual(wire.entrypoint(requests()[0]["body"]), "programmatic")

    def test_side_calls_are_auxiliary(self):
        body = {"messages": [], "metadata": {"session_id": SID, "call_type": "title_generation", "client_name": "vibe_cli"}}
        self.assertEqual(wire.wire_fields("/v1/chat/completions", {}, body, {})["request_class"], "auxiliary")

    def test_another_provider_by_its_affinity(self):
        """To an OpenAI-compatible server: no metadata, its session in x-affinity, taken when Vibe's store has it."""
        body = {"messages": [{"role": "user", "content": "hi"}], "tools": [{}]}
        self.assertEqual(wire.wire_fields("/v1/chat/completions", {"x-affinity": SID, "user-agent": "python-httpx2/2.16.0"}, body, {}),
                         {"session_id": SID, "session_source": "header", "request_class": "main"})
        self.assertEqual(wire.wire_fields("/v1/chat/completions", {"x-affinity": "not-a-session"}, body, {}), {})
        self.assertEqual(wire.wire_fields("/v1/messages", {"user-agent": "claude-cli/2.1.301"}, body, {}), {})

    def test_the_registry_gives_them_to_vibe(self):
        r = requests()[0]
        found = clients.wire_fields(r["path"], {k.lower(): v for k, v in r["headers"].items()}, r["body"], {})
        self.assertEqual(found["session_id"], SID)

    def test_through_the_mistral_parser(self):
        r = requests()[0]
        req = tutils.treq(host="api.mistral.ai", port=443, scheme=b"https", method=b"POST", path=r["path"].encode(),
                          content=json.dumps(r["body"]).encode(),
                          headers=Headers([(k.encode(), str(v).encode()) for k, v in r["headers"].items()
                                           if k.lower() != "content-length"]),
                          timestamp_start=1000.0, timestamp_end=1000.1)
        usage = {"prompt_tokens": 1234, "completion_tokens": 56, "total_tokens": 1290, "prompt_tokens_details": {"cached_tokens": 1024}}
        body = (f"data: {json.dumps({'id': 'cmpl-1', 'model': 'mistral-medium-3-5', 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': 'ok'}, 'finish_reason': 'stop'}], 'usage': usage})}\n\n"
                "data: [DONE]\n\n").encode()
        resp = tutils.tresp(status_code=200, content=body, timestamp_start=1000.4, timestamp_end=1001.4,
                            headers=Headers([(b"content-type", b"text/event-stream")]))
        call = MistralParser().parse(tflow.tflow(req=req, resp=resp))
        self.assertEqual((call.session_id, call.session_source, call.request_class), (SID, "body", "main"))
        self.assertEqual((call.tokens_in, call.cache_read_tokens), (210, 1024))

    def test_user_agent(self):
        m = UA.match("mistral-client-python/Mistral-Vibe/3.1.3")
        self.assertEqual((m.group("product"), m.group("version")), ("mistral-client-python/Mistral-Vibe", "3.1.3"))
        self.assertEqual(clients.CLIENTS["vibe"].user_agent(m.group("product"), []), "unknown")
        m = UA.match("claude-cli/2.1.301 (external, cli)")  # unchanged for the others
        self.assertEqual((m.group("product"), m.group("version"), m.group("comment")), ("claude-cli", "2.1.301", "external, cli"))
        self.assertIsNone(clients.CLIENTS["vibe"].user_agent("claude-cli", ["cli"]))


#### [collected into the database] ####
class CollectTest(Home):
    def test_collected_once_with_its_facts(self):
        conn = db.connect(self.tmp / "lucidia.sqlite")
        self.addCleanup(conn.close)
        client = clients.CLIENTS["vibe"]
        first = collect_client(conn, client, None, None)
        self.assertGreater(first.events, 10)
        self.assertEqual(collect_client(conn, client, None, None).events, 0)
        events = repository.list_harness_events(conn, SID)
        self.assertEqual({e["client"] for e in events}, {"vibe"})
        self.assertEqual(clients.session_facts(conn, [SID])[SID]["workdir"], "/home/user/lab/work")
        self.assertEqual(clients.session_starters(conn, [SID]), {SID: "person"})
        used = {(i.kind, i.name): i.uses for i in client.observe(conn, events)}
        self.assertEqual(used[("tool", "file_system.read_file")], 2)
        self.assertEqual(used[("hook", "log-tools")], 1)


#### [connect, scan] ####
class ConnectTest(Home):
    def test_its_env_file(self):
        self.assertEqual(CONNECTOR.file(), self.home / ".env")
        self.assertTrue(CONNECTOR.installed())
        self.assertIn("vibe", clients.CONNECTORS)
        connect.write(CONNECTOR.file(), CONNECTOR.format, {"HTTPS_PROXY": "http://127.0.0.1:9080", "MISTRAL_API_KEY": None})
        self.assertEqual(connect.read(CONNECTOR.file(), CONNECTOR.format)["HTTPS_PROXY"], "http://127.0.0.1:9080")
        self.assertEqual(oct(CONNECTOR.file().stat().st_mode & 0o777), "0o600")


class ScanTest(Home):
    def test_what_it_finds(self):
        shutil.copy(FIXTURE / "hooks.toml", self.home / "hooks.toml")
        (self.home / "AGENTS.md").write_text("# mine\n")
        skill = self.home / "skills" / "lab-skill"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: lab-skill\ndescription: A lab skill.\n---\nbody\n")
        (self.home / "config.toml").write_text(
            'active_model = "mistral-medium-3.5"\ndisabled_skills = ["lab-*"]\n'
            '[[mcp_servers]]\nname = "linear"\ntransport = "streamable-http"\nurl = "https://mcp.linear.app/mcp"\n')
        (self.home / ".env").write_text("MISTRAL_API_KEY=secret-value\n")
        items = scan()
        by = {(i.kind, i.name): i for i in items}
        self.assertIn(("client", "Mistral Vibe"), by)
        self.assertEqual(by[("hook", "log-tools")].section, "post_tool")
        self.assertEqual(by[("skill", "lab-skill")].status, "disabled")
        self.assertEqual(by[("mcp_server", "linear")].detail["type"], "streamable-http")
        self.assertIn(("instructions", "AGENTS.md"), by)
        self.assertIn(("variable", "MISTRAL_API_KEY"), by)
        self.assertNotIn("secret-value", json.dumps([i.__dict__ for i in items], default=str))


if __name__ == "__main__":
    unittest.main()
