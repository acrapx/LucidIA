# Where the programs behind the proxy's listeners run (capture/stack/runtime.py), read from a /proc made up here: a
# server run as a system service on every interface, a gateway in a Docker container reached through docker-proxy, a
# server of this user's session, one stopped. Nothing of the machine is read, no port is opened.
# Run: .venv/bin/python -m unittest discover -s tests
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lucidia.capture.stack import runtime
from lucidia.parsers.local_server import BY_ID

# /proc/net/tcp: header, then sl local rem st ... inode (10th column)
TCP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:0FA0 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 4001 1
   1: 0100007F:1F9A 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 4002 1
   2: 0100007F:1F9B 00000000:0000 01 00000000:00000000 00:00000000 00000000  1000        0 4003 1
"""
TCP6 = """  sl  local_address                         remote_address                        st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 00000000000000000000000000000000:2CAA 00000000000000000000000000000000:0000 0A 00000000:00000000 00:00000000 00000000   999        0 5001 1
"""


def make_proc(root: Path) -> Path:
    (root / "net").mkdir(parents=True)
    (root / "net" / "tcp").write_text(TCP)
    (root / "net" / "tcp6").write_text(TCP6)

    def process(pid, comm, args, cgroup, sockets=()):
        d = root / str(pid)
        (d / "fd").mkdir(parents=True)
        (d / "comm").write_text(comm + "\n")
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in args) + b"\0")
        (d / "cgroup").write_text(f"0::{cgroup}\n")
        for n, inode in enumerate(sockets):
            os.symlink(f"socket:[{inode}]", d / "fd" / str(n + 3))

    process(2589, "ollama", ["/usr/local/bin/ollama", "serve"], "/system.slice/ollama.service")  # its socket: not readable
    process(831534, "litellm", ["/app/.venv/bin/python3", "/app/.venv/bin/litellm", "--config", "/app/config.yaml", "--port", "4000"],
            "/system.slice/docker-e08caf04eb28d802c7e337134d938a0fdf35a45a76a36af324fe22a0f87d542c.scope")
    process(831634, "docker-proxy", ["/usr/bin/docker-proxy", "-proto", "tcp", "-host-ip", "127.0.0.1", "-host-port", "4000",
                                     "-container-ip", "172.26.0.3", "-container-port", "4000"], "/system.slice/docker.service")
    process(4242, "llama-server", ["/home/u/llama.cpp/build/bin/llama-server", "--port", "8090"],
            "/user.slice/user-1000.slice/session-2.scope", sockets=[4002])
    return root


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proc = make_proc(Path(self.tmp.name))
        self.ask = mock.Mock(side_effect=lambda url: {"version": "0.20.1"} if url.endswith("/api/version") else "ok")

    def tearDown(self):
        self.tmp.cleanup()

    def run_program(self, sid, port, connects=False, on_path=()):
        with mock.patch.object(runtime, "_connects", return_value=connects):
            return runtime.program(BY_ID[sid], port, proc=self.proc, ask=self.ask,
                                   find=lambda name: f"/usr/bin/{name}" if name in on_path else None)

    def test_not_installed_when_nothing_of_it_is_here(self):
        self.ask.side_effect = None
        self.ask.return_value = None
        empty = Path(self.tmp.name) / "empty"
        (empty / "net").mkdir(parents=True)
        with mock.patch.object(runtime, "_connects", return_value=False):
            p = runtime.program(BY_ID["litellm"], 4001, proc=empty, ask=self.ask, find=lambda name: None)
        self.assertEqual((p["state"], p["installed"]), ("stopped", False))

    def test_installed_when_stopped_but_on_the_path(self):
        self.ask.side_effect = None
        self.ask.return_value = None
        empty = Path(self.tmp.name) / "empty"
        (empty / "net").mkdir(parents=True)
        with mock.patch.object(runtime, "_connects", return_value=False):
            p = runtime.program(BY_ID["ollama"], 11434, proc=empty, ask=self.ask, find=lambda name: "/usr/bin/ollama")
        self.assertEqual((p["state"], p["installed"]), ("stopped", True))

    def test_installed_when_it_runs(self):
        self.assertTrue(self.run_program("llamacpp", 8090)["installed"])

    def test_listeners(self):
        found = runtime.listeners(self.proc)
        self.assertEqual(found[4000], [("127.0.0.1", 4001)])
        self.assertEqual(found[11434], [("::", 5001)])
        self.assertNotIn(8091, found)  # not listening (state 01)

    def test_system_service_on_every_interface(self):
        p = self.run_program("ollama", 11434)
        self.assertEqual((p["state"], p["binds"], p["exposed"], p["version"]), ("running", ["0.0.0.0"], True, "0.20.1"))
        self.assertEqual(p["where"]["kind"], "host")
        self.assertEqual(p["where"]["how"], "system service ollama")
        self.assertEqual(p["where"]["pid"], 2589)

    def test_container_behind_docker_proxy(self):
        p = self.run_program("litellm", 4000)
        self.assertEqual((p["state"], p["binds"], p["exposed"]), ("running", ["127.0.0.1"], False))
        self.assertEqual(p["where"]["kind"], "container")
        self.assertEqual(p["where"]["how"], "Docker container e08caf04eb28")
        self.assertEqual(p["where"]["pid"], 831534)
        self.assertEqual(p["where"]["forwarded"]["ip"], "172.26.0.3")

    def test_own_process_holding_the_port(self):
        p = self.run_program("llamacpp", 8090)
        self.assertEqual(p["where"]["pid"], 4242)
        self.assertEqual((p["where"]["kind"], p["where"]["how"]), ("host", "started from a session"))
        self.assertEqual(p["where"]["found_by"], "the process holding the port")

    def test_stopped(self):
        self.ask.side_effect = None
        self.ask.return_value = None
        p = self.run_program("llamacpp", 8095)
        self.assertEqual(p["state"], "stopped")
        self.assertIn("another port", p["note"])  # its process runs, nothing on the expected port

    def test_holds_the_port_but_does_not_answer(self):
        self.ask.side_effect = None
        self.ask.return_value = None
        self.assertEqual(self.run_program("litellm", 4000)["state"], "unhealthy")

    def test_firewall_forward_without_socket(self):
        # Docker without its userland proxy: no listening socket here, the port still answers
        p = self.run_program("litellm", 4010, connects=True)
        self.assertEqual(p["state"], "running")
        self.assertEqual(p["where"]["kind"], "container")

    def test_vm(self):
        d = self.proc / "777"
        (d / "fd").mkdir(parents=True)
        (d / "comm").write_text("qemu-system-x86\n")
        (d / "cmdline").write_bytes(b"qemu-system-x86_64\0-netdev\0user,id=n0,hostfwd=tcp::8090-:8080\0")
        (d / "cgroup").write_text("0::/machine.slice/x.scope\n")
        p = self.run_program("llamacpp", 8090)  # the session's llama-server holds 8090 in this /proc: it wins
        self.assertEqual(p["where"]["kind"], "host")
        with mock.patch.object(runtime, "_connects", return_value=True):
            p = runtime.program(BY_ID["llamacpp"], 8090, sockets={}, proc=self.proc, ask=self.ask)
        self.assertEqual(p["where"]["kind"], "vm")

    def test_command_line_secrets_hidden(self):
        p = self.run_program("litellm", 4000)
        self.assertEqual(p["where"]["command"][-2:], ["--port", "4000"])
        d = self.proc / "888"
        d.mkdir()
        (d / "cmdline").write_bytes(b"\0".join([b"server", b"--api-key", b"sk-123", b"--token=abc", b"--model", b"/m/a.gguf",
                                                 b"API_KEY=xyz", b"--url", b"http://u:pw@h:1/v1", b"/opt/key/file",
                                                 b"--mode", b"reverse:http://127.0.0.1:8090@127.0.0.1:9082"]) + b"\0")
        self.assertEqual(runtime.command(888, self.proc),
                         ["server", "--api-key", "•••", "--token=•••", "--model", "/m/a.gguf", "API_KEY=•••", "--url",
                          "http://u:•••@h:1/v1", "/opt/key/file", "--mode", "reverse:http://127.0.0.1:8090@127.0.0.1:9082"])


if __name__ == "__main__":
    unittest.main()
