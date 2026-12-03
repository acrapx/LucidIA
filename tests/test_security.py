# The network and file protections: the forward listener on this machine only and never relaying to it, the pages
# answering only requests that name this machine, the dashboard kept on the loopback, the data folder private, the logs
# bounded. Nothing of the machine is read or changed: temporary folders only.
# Run: .venv/bin/python -m unittest discover -s tests
import stat
import tempfile
import unittest
from pathlib import Path

from lucidia.capture.mitm import manager
from lucidia.capture.mitm.guard import refused
from lucidia.config import secure_data_dir
from lucidia.core import settings
from lucidia.core.process import rotate
from lucidia.dashboard.app import local_host

OPTIONS = {**manager.DEFAULTS, "addon": None}


class ForwardListenerTest(unittest.TestCase):
    def test_listens_on_this_machine_only(self):
        cmd = manager.command(OPTIONS)
        mode = cmd[cmd.index("--mode") + 1]
        self.assertEqual(mode, f"regular@127.0.0.1:{OPTIONS['forward_port']}")

    def test_refuses_this_machine_in_any_form(self):
        for host in ("127.0.0.1", "127.0.0.53", "::1", "[::1]", "localhost", "LOCALHOST.", "api.localhost",
                     "0.0.0.0", "::", "::ffff:127.0.0.1", "127.1", "2130706433", "0x7f.0.0.1"):
            with self.subTest(host=host):
                self.assertIsNotNone(refused("regular", host))

    def test_refuses_link_local(self):
        for host in ("169.254.169.254", "fe80::1", "fe80::1%eth0"):
            with self.subTest(host=host):
                self.assertIsNotNone(refused("regular", host))

    def test_relays_the_internet_and_the_network(self):
        for host in ("api.anthropic.com", "1.1.1.1", "192.168.1.20", "10.10.5.3", "2606:4700::1111", "litellm.lan"):
            with self.subTest(host=host):
                self.assertIsNone(refused("regular", host))

    def test_reverse_listeners_are_not_concerned(self):
        self.assertIsNone(refused("reverse", "127.0.0.1"))  # each forwards to the local server set for it

    def test_no_destination(self):
        self.assertIsNone(refused("regular", None))


class HostHeaderTest(unittest.TestCase):
    def test_this_machine(self):
        for header in ("127.0.0.1:9084", "127.0.0.1", "localhost:9084", "LOCALHOST", "[::1]:9084", "[::1]"):
            with self.subTest(header=header):
                self.assertTrue(local_host(header))

    def test_another_name_or_none(self):
        # DNS rebinding: a website whose name now resolves to 127.0.0.1 still sends its own name.
        for header in ("rebind.example:9084", "rebind.example", "10.10.5.3:9084", "localhost.example.com:9084",
                       "[fe80::1]:9084", "", None, "[::1"):
            with self.subTest(header=header):
                self.assertFalse(local_host(header))


class DashboardInterfaceTest(unittest.TestCase):
    DEFAULTS = {"host": "127.0.0.1", "port": 9084}

    def test_loopback_accepted(self):
        for host in ("127.0.0.1", "::1"):
            with self.subTest(host=host):
                self.assertEqual(settings.validate("dashboard", {"host": host}, self.DEFAULTS, {})["host"], host)

    def test_network_refused_until_authentication(self):
        for host in ("0.0.0.0", "10.10.5.3", "::"):
            with self.subTest(host=host), self.assertRaises(settings.Invalid) as raised:
                settings.validate("dashboard", {"host": host}, self.DEFAULTS, {})
            self.assertIn("host", raised.exception.errors)

    def test_is_loopback(self):
        self.assertTrue(all(map(settings.is_loopback, ("127.0.0.1", "127.0.1.1", "::1", "[::1]", "localhost"))))
        self.assertFalse(any(map(settings.is_loopback, ("0.0.0.0", "10.10.5.3", "example.com", ""))))


class DataFolderTest(unittest.TestCase):
    def test_group_and_other_permissions_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "lucidia"
            (data / "backups").mkdir(parents=True)
            files = [data / "lucidia.sqlite", data / "mitmdump.log", data / "backups" / "claude_code-settings.json"]
            for f in files:
                f.write_text("x")
                f.chmod(0o664)
            data.chmod(0o775)
            secure_data_dir(data)
            self.assertEqual(stat.S_IMODE(data.stat().st_mode), 0o700)
            for f in files:
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600, f.name)

    def test_owner_permissions_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "run.sh"
            script.write_text("x")
            script.chmod(0o755)
            secure_data_dir(Path(tmp))
            self.assertEqual(stat.S_IMODE(script.stat().st_mode), 0o700)


class LogRotationTest(unittest.TestCase):
    def test_big_log_moved_aside(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "mitmdump.log"
            log.write_text("old\n")
            (Path(tmp) / "mitmdump.log.1").write_text("older\n")
            self.assertTrue(rotate(log, limit=2))
            self.assertFalse(log.exists())
            self.assertEqual((Path(tmp) / "mitmdump.log.1").read_text(), "old\n")  # the older one dropped

    def test_small_or_missing_log_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "collector.log"
            self.assertFalse(rotate(log, limit=2))
            log.write_text("x")
            self.assertFalse(rotate(log, limit=2))
            self.assertTrue(log.exists())


if __name__ == "__main__":
    unittest.main()
