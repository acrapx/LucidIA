# The proxy's listeners, each with its switch (forward, and one reverse per local server and gateway), and where a
# gateway sends the models it routes (capture/stack/gateways.py: destinations), as the network map draws
# them. Nothing of the machine is read: a config given as a dict, the options as the settings would give them.
# Run: .venv/bin/python -m unittest discover -s tests
import unittest
from pathlib import Path
from unittest import mock

from lucidia.capture.mitm import manager
from lucidia.capture.stack import gateways
from lucidia.core import settings

OPTIONS = {**manager.DEFAULTS, "addon": None}


def modes(options: dict) -> list[str]:
    with mock.patch.object(Path, "exists", lambda self: True):  # no mitmdump needed to build its command
        cmd = manager.command(options)
    return [cmd[i + 1] for i, a in enumerate(cmd) if a == "--mode"]


class SwitchesTest(unittest.TestCase):
    def test_every_listener_on_by_default(self):
        self.assertEqual(len(modes(OPTIONS)), 4)
        self.assertTrue(modes(OPTIONS)[0].startswith("regular@"))

    def test_one_off_at_a_time(self):
        for key, gone in (("forward_enabled", "regular@"), ("llamacpp_enabled", "@127.0.0.1:9082"),
                          ("ollama_enabled", "@127.0.0.1:9085"), ("litellm_enabled", "@127.0.0.1:9086")):
            found = modes({**OPTIONS, key: False})
            self.assertEqual(len(found), 3, key)
            self.assertFalse([m for m in found if gone in m], key)

    def test_every_one_off_cannot_start(self):
        off = {**OPTIONS, "forward_enabled": False, "llamacpp_enabled": False, "ollama_enabled": False, "litellm_enabled": False}
        with self.assertRaises(manager.MitmdumpNotFound):
            modes(off)
        with self.assertRaises(settings.Invalid) as raised:
            settings.validate("proxy", off, manager.DEFAULTS, {})
        self.assertIn("forward_enabled", raised.exception.errors)

    def test_a_switch_is_a_setting(self):
        keys = {f["key"]: f["type"] for f in settings.FIELDS["proxy"]}
        for key in ("forward_enabled", "llamacpp_enabled", "ollama_enabled", "litellm_enabled"):
            self.assertEqual(keys.get(key), "bool", key)

    def test_a_run_started_before_the_switches(self):
        self.assertTrue(manager.forward_on({}))  # an older run's options have no key: it was open


class DestinationsTest(unittest.TestCase):
    CONFIG = {"model_list": [
        {"model_name": "claude-*", "litellm_params": {"model": "anthropic/*"}},
        {"model_name": "big", "litellm_params": {"model": "mistral/mistral-large-latest", "api_key": "os.environ/K"}},
        {"model_name": "small", "litellm_params": {"model": "mistral/mistral-small-latest"}},
        {"model_name": "llama", "litellm_params": {"model": "openai/x", "api_base": "http://host.docker.internal:8090/v1"}},
        {"model_name": "llama-seen", "litellm_params": {"model": "openai/x", "api_base": "http://172.17.0.1:9082/v1"}},
        {"model_name": "other", "litellm_params": {"model": "openai/x", "api_base": "http://127.0.0.1:8080/v1"}},
        {"model_name": "remote", "litellm_params": {"model": "openai/x", "api_base": "https://api.example.test/v1"}},
        {"litellm_params": {"model": "nameless"}},
    ]}

    def by_id(self, opts=OPTIONS) -> dict:
        return {d["id"]: d for d in gateways.destinations(self.CONFIG, opts)}

    def test_one_place_per_destination(self):
        found = self.by_id()
        self.assertEqual(found["provider:anthropic"]["aliases"], ["claude-*"])
        self.assertEqual(found["provider:mistral"]["aliases"], ["big", "small"])
        self.assertEqual(found["server:llamacpp"]["kind"], "server")  # its own port, seen from a container
        self.assertEqual(found["listener:llamacpp"]["aliases"], ["llama-seen"])  # through LucidIA: that leg is seen
        self.assertEqual(found["local:8080"]["kind"], "local")
        self.assertEqual(found["provider:openai@api.example.test"]["host"], "api.example.test")
        self.assertEqual(len(found), 6)

    def test_a_listener_turned_off_is_not_a_way(self):
        found = self.by_id({**OPTIONS, "llamacpp_enabled": False})
        self.assertNotIn("listener:llamacpp", found)
        self.assertEqual(found["local:9082"]["aliases"], ["llama-seen"])

    def test_no_credential_comes_out(self):
        self.assertNotIn("os.environ/K", repr(gateways.destinations(self.CONFIG, OPTIONS)))


if __name__ == "__main__":
    unittest.main()
