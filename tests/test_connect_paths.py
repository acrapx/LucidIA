# The four ways a harness reaches its model (core/connect.py): direct, lucidia, litellm, litellm+lucidia. A fake home and
# a fake data folder, and no harness service restarted: nothing of the machine is read or written.
# Run: .venv/bin/python -m unittest discover -s tests
import dataclasses
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lucidia import clients
from lucidia.core import connect

OPTIONS = {"forward_port": 9080, "reverse_host": "127.0.0.1", "reverse_port": 9082, "local_target_port": 8090,
           "ollama_port": 9085, "ollama_target_port": 11434, "litellm_port": 9086, "litellm_target_port": 4000,
           "litellm_enabled": True}
FORWARD = ("HTTPS_PROXY", "NO_PROXY", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "GIT_SSL_CAINFO")


class PathsTest(unittest.TestCase):
    def test_the_ways(self):
        self.assertEqual(connect.paths(), ["direct", "lucidia", "litellm", "litellm+lucidia", "llamacpp", "llamacpp+lucidia",
                                           "ollama", "ollama+lucidia"])
        self.assertEqual(connect.parse_path("ollama+lucidia"), ("ollama", True))

    def test_parse_and_back(self):
        for path, expected in {"direct": ("direct", False), "lucidia": ("direct", True), "litellm": ("litellm", False),
                               "litellm+lucidia": ("litellm", True)}.items():
            self.assertEqual(connect.parse_path(path), expected)
            self.assertEqual(connect.path_of(*expected), path)

    def test_a_way_that_is_none(self):
        for path in ("", "lucidia+litellm", "litellm+", "nothing", "litellm+direct", "direct+lucidia"):
            with self.assertRaises(ValueError, msg=path):
                connect.parse_path(path)


class ReachTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lucidia-connect-"))
        self.home = self.tmp / "claude"
        self.home.mkdir()
        self.file = self.home / "settings.json"
        self.file.write_text(json.dumps({"permissions": {"allow": ["Read"]}, "env": {
            "FOO": "1", "ANTHROPIC_BASE_URL": "https://example.test", "ANTHROPIC_CUSTOM_HEADERS": "x-litellm-api-key: Bearer sk-x"}}))
        (self.tmp / "ca.pem").write_text("-----BEGIN CERTIFICATE-----\nCA\n-----END CERTIFICATE-----\n")
        self.options = dict(OPTIONS)
        # the connectors as they are, with nothing that restarts a harness's service (Hermes's gateway is a real one)
        connectors = {i: dataclasses.replace(c, reload=None) for i, c in clients.CONNECTORS.items()}
        # every harness's home in the temporary folder: a connector left on its real home writes this machine's files
        for patcher in (mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.home), "HERMES_HOME": str(self.tmp / "hermes"),
                                                     "VIBE_HOME": str(self.tmp / "vibe")}),
                        mock.patch.object(connect, "_connectors", lambda: connectors),
                        mock.patch.object(connect, "STATE_FILE", self.tmp / "connections.json"),
                        mock.patch.object(connect, "BACKUP_DIR", self.tmp / "backups"),
                        mock.patch.object(connect, "BUNDLE_FILE", self.tmp / "ca-bundle.pem"),
                        mock.patch.object(connect, "proxy_ca", lambda: self.tmp / "ca.pem"),
                        mock.patch.object(connect, "options", lambda: dict(self.options))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def env(self) -> dict:
        return json.loads(self.file.read_text())["env"]

    def test_each_way_writes_what_it_needs(self):
        sets = {"lucidia": FORWARD, "litellm+lucidia": (*FORWARD, "ANTHROPIC_BASE_URL"), "litellm": ("ANTHROPIC_BASE_URL",)}
        for path, written in sets.items():
            result = connect.reach("claude_code", path)
            env = self.env()
            self.assertEqual(result["path"], path, path)
            self.assertEqual([k for k in FORWARD if k in env], [k for k in FORWARD if k in written], path)
            # the address written by hand stays until a route needs the variable
            self.assertEqual(env["ANTHROPIC_BASE_URL"] == "https://example.test", path == "lucidia", path)

    def test_the_addresses(self):
        connect.reach("claude_code", "litellm+lucidia")
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9086")  # the listener in the proxy
        self.assertEqual(self.env()["HTTPS_PROXY"], "http://127.0.0.1:9080")
        status = connect.status("claude_code")
        self.assertEqual((status["state"], status["path"], status["want"]), ("connected", "litellm+lucidia", "litellm+lucidia"))
        connect.reach("claude_code", "litellm")
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4000")  # LiteLLM itself
        status = connect.status("claude_code")
        self.assertEqual((status["state"], status["path"], status["wanted"]), ("off", "litellm", False))
        self.assertIn("does not see its calls", status["detail"])

    def test_the_proxy_stopping_keeps_the_route(self):
        connect.reach("claude_code", "litellm+lucidia")
        connect.disconnect_all()  # the proxy stops
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4000")  # back on LiteLLM, not on the provider
        self.assertFalse(any(k in self.env() for k in FORWARD))
        self.assertEqual(connect.status("claude_code")["want"], "litellm+lucidia")  # and still wants to be watched
        connect.connect_wanted()  # the proxy starts
        self.assertEqual(connect.status("claude_code")["path"], "litellm+lucidia")

    def test_the_proxy_stopping_with_no_route(self):
        connect.reach("claude_code", "lucidia")
        connect.disconnect_all()
        self.assertEqual(connect.status("claude_code")["path"], "direct")
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "https://example.test")  # never touched
        connect.connect_wanted()
        self.assertEqual(connect.status("claude_code")["path"], "lucidia")

    def test_direct_puts_everything_back(self):
        before = json.loads(self.file.read_text())
        for path in ("litellm+lucidia", "lucidia", "litellm", "litellm+lucidia"):
            connect.reach("claude_code", path)
        result = connect.reach("claude_code", "direct")
        self.assertEqual(json.loads(self.file.read_text()), before)  # the hand-written address is back too
        self.assertEqual(result["path"], "direct")
        self.assertNotIn("claude_code", json.loads((self.tmp / "connections.json").read_text()).get("clients", {}))
        self.assertEqual(connect.status("claude_code")["want"], "direct")

    def test_a_value_changed_by_hand_is_left_alone(self):
        connect.reach("claude_code", "litellm")
        data = json.loads(self.file.read_text())
        data["env"]["ANTHROPIC_BASE_URL"] = "https://mine.test"
        self.file.write_text(json.dumps(data))
        self.assertEqual(connect.status("claude_code")["state"], "elsewhere")
        result = connect.reach("claude_code", "direct")
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "https://mine.test")
        self.assertEqual(result["kept"], ["ANTHROPIC_BASE_URL"])

    def test_the_credential_is_never_written_nor_read(self):
        connect.reach("claude_code", "litellm+lucidia")
        self.assertEqual(self.env()["ANTHROPIC_CUSTOM_HEADERS"], "x-litellm-api-key: Bearer sk-x")  # the user's, as it was
        status = connect.status("claude_code")
        self.assertEqual(status["credentials"], ["ANTHROPIC_CUSTOM_HEADERS"])  # its name, not its value
        self.assertNotIn("sk-x", json.dumps(status))
        self.assertNotIn("sk-x", (self.tmp / "connections.json").read_text())

    def test_the_listener_turned_off(self):
        self.options["litellm_enabled"] = False
        with self.assertRaises(connect.NotConnectable) as raised:
            connect.reach("claude_code", "litellm+lucidia")
        self.assertIn("listener is off", str(raised.exception))
        connect.reach("claude_code", "litellm")  # not watched: no listener needed
        self.assertEqual(connect.status("claude_code")["path"], "litellm")
        self.assertFalse(connect.status("claude_code")["gateways"][0]["listener"])

    def test_the_forward_listener_turned_off(self):
        self.options["forward_enabled"] = False
        with self.assertRaises(connect.NotConnectable) as raised:
            connect.reach("claude_code", "lucidia")
        self.assertIn("forward listener is off", str(raised.exception))
        connect.reach("claude_code", "litellm+lucidia")  # through the gateway's listener: its address only
        env = self.env()
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9086")
        self.assertFalse(set(FORWARD) & set(env))
        self.assertEqual(connect.status("claude_code")["path"], "litellm+lucidia")
        self.assertFalse((self.tmp / "ca-bundle.pem").exists())  # no bundle: nothing points at it

    def test_a_harness_that_cannot_go_through_a_gateway(self):
        (self.tmp / "hermes").mkdir()
        (self.tmp / "hermes" / ".env").write_text("A=1\n")
        with self.assertRaises(connect.NotConnectable) as raised:
            connect.reach("hermes", "litellm")
        self.assertIn("Hermes sends its subscription token", str(raised.exception))
        gateway = connect.status("hermes")["gateways"][0]
        self.assertFalse(gateway["supported"])
        self.assertIn("Hermes", gateway["why"])
        connect.reach("hermes", "lucidia")  # the other two still work
        self.assertEqual(connect.status("hermes")["path"], "lucidia")

    def test_through_a_local_server_needs_a_model(self):
        with self.assertRaises(connect.NotConnectable) as raised:
            connect.reach("claude_code", "ollama+lucidia")
        self.assertIn("pick a model", str(raised.exception))
        result = connect.reach("claude_code", "ollama+lucidia", "qwen3-coder:30b")
        env = self.env()
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "http://127.0.0.1:9085")  # Ollama's listener in the proxy
        self.assertEqual({env[v] for v in clients.CONNECTORS["claude_code"].model_vars}, {"qwen3-coder:30b"})
        self.assertEqual((result["path"], result["model"], result["state"]), ("ollama+lucidia", "qwen3-coder:30b", "connected"))
        # the proxy stopping: straight to Ollama, the model kept; starting: back through its listener
        connect.disconnect_all()
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "http://127.0.0.1:11434")
        self.assertEqual(self.env()["ANTHROPIC_MODEL"], "qwen3-coder:30b")
        connect.connect_wanted()
        self.assertEqual(connect.status("claude_code")["path"], "ollama+lucidia")
        # another server, another model; then direct puts everything back
        connect.reach("claude_code", "llamacpp", "gpt-oss-20b")
        self.assertEqual((self.env()["ANTHROPIC_BASE_URL"], self.env()["ANTHROPIC_MODEL"]), ("http://127.0.0.1:8090", "gpt-oss-20b"))
        self.assertEqual(connect.status("claude_code")["path"], "llamacpp")
        connect.reach("claude_code", "direct")
        self.assertNotIn("ANTHROPIC_MODEL", self.env())
        self.assertEqual(self.env()["ANTHROPIC_BASE_URL"], "https://example.test")

    def test_a_gateway_with_or_without_a_model(self):
        connect.reach("claude_code", "litellm")
        self.assertNotIn("ANTHROPIC_MODEL", self.env())  # its usual models, mapped by the gateway's aliases
        connect.reach("claude_code", "litellm", "local-qwen")
        self.assertEqual(connect.status("claude_code")["model"], "local-qwen")
        connect.reach("claude_code", "litellm+lucidia")  # the same route: the model picked stays
        self.assertEqual(self.env()["ANTHROPIC_MODEL"], "local-qwen")

    def test_a_harness_not_on_the_machine(self):
        with self.assertRaises(connect.NotConnectable):
            connect.reach("hermes", "lucidia")

    def test_the_old_calls_still_work(self):
        self.assertEqual(connect.connect("claude_code")["path"], "lucidia")
        self.assertEqual(connect.disconnect("claude_code")["path"], "direct")
        connect.reach("claude_code", "litellm")
        self.assertEqual(connect.connect("claude_code")["path"], "litellm+lucidia")  # it keeps its route
        self.assertEqual(connect.disconnect("claude_code", forget=False)["path"], "litellm")  # the proxy stopping
        self.assertEqual(connect.disconnect("claude_code")["path"], "direct")


if __name__ == "__main__":
    unittest.main()
