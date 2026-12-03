# A program behind a listener on another machine (parsers/local_server.py: its address), and a gateway's routes read
# from its admin API with the key of the settings (capture/stack/gateways.py: view), the key kept out of services.json
# (core/settings.py). No network: the answers are made up here; the settings live in a temporary folder.
# Run: .venv/bin/python -m unittest discover -s tests
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lucidia.capture.mitm import manager
from lucidia.capture.stack import gateways, runtime
from lucidia.core import settings
from lucidia.parsers.local_server import BY_ID, is_this_machine, target_url

OPTS = dict(manager.DEFAULTS)  # the proxy's defaults: its listeners, their ports and addresses
MODEL_INFO = {"data": [
    {"model_name": "mistral-large", "litellm_params": {"model": "mistral/mistral-large-latest", "api_key": "sk-…"}, "model_info": {}},
    {"model_name": "qwen", "litellm_params": {"model": "openai/qwen", "api_base": "http://localhost:8080/v1"},
     "model_info": {"db_model": True}},
]}


class AddressTest(unittest.TestCase):
    def test_this_machine(self):
        self.assertTrue(is_this_machine("127.0.0.1"))
        self.assertTrue(is_this_machine("localhost"))
        self.assertFalse(is_this_machine("203.0.113.9"))  # TEST-NET-3: never one of this machine's addresses
        self.assertFalse(is_this_machine("no-such-host.invalid"))

    def test_target_url(self):
        litellm = BY_ID["litellm"]
        self.assertEqual(target_url(litellm, OPTS), "http://127.0.0.1:4000")
        self.assertEqual(target_url(litellm, {**OPTS, "litellm_target_host": "litellm.lan"}), "http://litellm.lan:4000")
        self.assertEqual(target_url(litellm, {**OPTS, "litellm_target_host": "fd00::2"}), "http://[fd00::2]:4000")

    def test_remote_program_reads_no_process(self):
        p = runtime.remote(BY_ID["litellm"], "litellm.lan", 4000, ask=lambda url: "I'm alive!")
        self.assertEqual((p["state"], p["where"]["kind"], p["where"]["pid"]), ("running", "remote", None))
        self.assertNotIn("command", p["where"])
        self.assertEqual(runtime.remote(BY_ID["litellm"], "litellm.lan", 4000, ask=lambda url: None)["state"], "stopped")


class SecretTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        self.patches = [mock.patch.object(settings, "SERVICES_FILE", folder / "services.json"),
                        mock.patch.object(settings, "SECRETS_FILE", folder / "secrets.json")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_kept_apart_and_private(self):
        values = settings.validate("proxy", {"litellm_api_key": "sk-admin", "litellm_target_host": "LiteLLM.lan"}, OPTS, {})
        self.assertEqual(values["litellm_target_host"], "litellm.lan")
        settings.save("proxy", values, OPTS)
        self.assertNotIn("sk-admin", settings.SERVICES_FILE.read_text())
        self.assertEqual(settings.secret("litellm_api_key"), "sk-admin")
        self.assertEqual(stat.S_IMODE(os.stat(settings.SECRETS_FILE).st_mode), 0o600)
        settings.save("proxy", {**values, "litellm_api_key": ""}, OPTS)  # empty: kept
        self.assertEqual(settings.secret("litellm_api_key"), "sk-admin")
        settings.save("proxy", {**values, "litellm_api_key": settings.CLEAR}, OPTS)  # "-": removed
        self.assertIsNone(settings.secret("litellm_api_key"))

    def test_address_checked(self):
        with self.assertRaises(settings.Invalid):
            settings.validate("proxy", {"litellm_target_host": "not a host!"}, OPTS, {})


class GatewayRoutesTest(unittest.TestCase):
    def answers(self, routes):
        """program_json answering like LiteLLM: alive, and `routes` for /model/info (None: refused)."""
        def ask(url, headers=None):
            if url.endswith("/health/liveliness"):
                return 200, "I'm alive!"
            if url.endswith("/model/info"):
                return (200, routes) if routes else (401, None)
            if url.endswith("/v1/models"):
                return 200, {"data": [{"id": "mistral-large"}, {"id": "qwen"}]}
            return None, None
        return ask

    def view(self, opts, key, routes):
        # its config file is never read for the map: reading it would fail the test
        with mock.patch.object(settings, "secret", return_value=key), \
             mock.patch("lucidia.capture.stack.base.program_json", self.answers(routes)), \
             mock.patch.object(gateways, "find_config", side_effect=AssertionError("config file read")), \
             mock.patch.object(gateways, "find_process", side_effect=AssertionError("process read")):
            return gateways.view(opts)[0]

    def test_from_its_api_on_another_machine(self):
        g = self.view({**OPTS, "litellm_target_host": "203.0.113.9"}, "sk-admin", MODEL_INFO)
        self.assertEqual((g["routes"], g["remote"], g["url"]), (True, True, "http://203.0.113.9:4000"))
        local = next(d for d in g["destinations"] if d["kind"] == "local")
        # "localhost" in a remote gateway's routes is its own machine, never one of LucidIA's servers
        self.assertEqual((local["machine"], local["aliases"], local["added"]), ("203.0.113.9", ["qwen"], ["qwen"]))
        self.assertNotIn("listening", local)

    def test_key_refused_no_routes(self):
        g = self.view({**OPTS, "litellm_target_host": "203.0.113.9"}, "sk-user", None)
        self.assertEqual((g["routes"], g["destinations"]), (False, []))
        self.assertIn("refused", g["problem"])

    def test_no_key_no_routes(self):
        g = self.view(OPTS, None, MODEL_INFO)  # local, a config file next to it: still nothing read without the key
        self.assertEqual((g["routes"], g["destinations"], g["remote"]), (False, [], False))
        self.assertIn("no admin key", g["problem"])


if __name__ == "__main__":
    unittest.main()
