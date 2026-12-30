# Where the programs LucidIA sits in front of run now (parsers/local_server.py: the local model servers and the
# gateways): whether something listens on each one's port, whether it answers like that program, and where its process
# lives: on this machine (a system service, a user service, a session), in a container, or in a virtual machine.
# Read without privileges, from /proc: the listening sockets (/proc/net/tcp), the processes they belong to (their open
# files, readable for this user's processes only), and for a process of another user, the command line of what
# forwards the port to it (Docker's docker-proxy, a VM's port forward) or the process that runs under the program's
# name, and its control group (/proc/<pid>/cgroup), which says which service or container it is part of. Read only.
import os
import re
import socket
from pathlib import Path, PurePath

from ...parsers.local_server import LOCAL_SERVERS, LocalServer, is_this_machine, target_host
from .base import local_json, which

PROC = Path("/proc")
LISTEN = "0A"  # the state of a listening socket in /proc/net/tcp
# The programs that run a virtual machine: a process of theirs is a VM, a port they hold is forwarded into one.
VM_PROGRAMS = ("qemu-system", "qemu-kvm", "vmware-vmx", "VBoxHeadless", "VirtualBoxVM", "firecracker", "cloud-hypervisor")
# Control groups of a container: (pattern on the cgroup path, the engine's name). The id follows the pattern.
CONTAINER_GROUPS = ((re.compile(r"docker[-/]([0-9a-f]{12,})"), "Docker"), (re.compile(r"libpod-([0-9a-f]{12,})"), "Podman"),
                    (re.compile(r"kubepods.*?([0-9a-f]{12,})"), "Kubernetes"), (re.compile(r"lxc\.payload\.([\w.-]+)"), "LXC"),
                    (re.compile(r"/lxc/([\w.-]+)"), "LXC"))


#### [sockets] ####
def _address(hex_addr: str) -> str:
    """The address of a /proc/net/tcp line ("0100007F" -> 127.0.0.1): IPv4, or IPv6 as 4 little-endian words."""
    raw = bytes.fromhex(hex_addr)
    if len(raw) == 4:
        return socket.inet_ntop(socket.AF_INET, raw[::-1])
    return socket.inet_ntop(socket.AF_INET6, b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4)))


def listeners(proc: Path = PROC) -> dict[int, list[tuple[str, int]]]:
    """Every listening TCP socket of this machine's network: {port: [(address, inode)]}. A container's own sockets are in
    its own network, not here: what is here is what this machine's programs can reach."""
    out: dict[int, list[tuple[str, int]]] = {}
    for name in ("tcp", "tcp6"):
        try:
            lines = (proc / "net" / name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) < 10 or parts[3] != LISTEN:
                continue
            addr, port = parts[1].split(":")
            out.setdefault(int(port, 16), []).append((_address(addr), int(parts[9])))
    return out


def shown_bind(address: str) -> str:
    """How a listening address reads: 0.0.0.0 for every interface, IPv6's [::] (which takes IPv4 too) included."""
    return "0.0.0.0" if address in ("0.0.0.0", "::") else f"[{address}]" if ":" in address else address


def loopback(address: str) -> bool:
    return address in ("127.0.0.1", "::1") or address.startswith("127.")


#### [processes] ####
def _read(path: Path) -> str | None:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return None


def _cmdline(pid: int, proc: Path = PROC) -> list[str]:
    try:
        return (proc / str(pid) / "cmdline").read_bytes().decode(errors="replace").split("\0")[:-1]
    except OSError:
        return []


def _pids(proc: Path = PROC) -> list[int]:
    return [int(p.name) for p in proc.iterdir() if p.name.isdigit()]


def socket_owners(inodes: set[int], proc: Path = PROC) -> dict[int, int]:
    """{inode: pid} of the sockets among `inodes` held by a process whose open files this user can read (its own)."""
    out: dict[int, int] = {}
    if not inodes:
        return out
    for pid in _pids(proc):
        try:
            fds = list((proc / str(pid) / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:["):
                inode = int(target[8:-1])
                if inode in inodes:
                    out[inode] = pid
    return out


def names(pid: int, proc: Path = PROC) -> set[str]:
    """The names a process runs under: its command name, its program, and the script an interpreter runs."""
    comm = (_read(proc / str(pid) / "comm") or "").strip()
    args = _cmdline(pid, proc)
    return {n for n in [comm, *(PurePath(a).name for a in args[:2])] if n}


def _user(pid: int, proc: Path = PROC) -> str | None:
    import pwd
    try:
        return pwd.getpwuid((proc / str(pid)).stat().st_uid).pw_name
    except (OSError, KeyError):
        return None


def _option(args: list[str], name: str) -> str | None:
    """`name X` or `name=X` in a command line."""
    for n, arg in enumerate(args):
        if arg == name and n + 1 < len(args):
            return args[n + 1]
        if arg.startswith(name + "="):
            return arg[len(name) + 1:]
    return None


#### [its command line] ####
SECRET_NAME = re.compile(r"key|token|secret|passw|auth|credential", re.I)
HIDDEN = "•••"


def command(pid: int, proc: Path = PROC) -> list[str]:
    """The command line a process runs (/proc/<pid>/cmdline, readable for every process unless /proc hides them), its
    secrets hidden: the value of an option named like a key, a token or a password (`--api-key X`, `--token=X`,
    `API_KEY=X`), and the password of an address (`http://user:pass@host`)."""
    args = _cmdline(pid, proc)
    out = []
    for n, arg in enumerate(args):
        name, eq, _ = arg.partition("=")
        if eq and SECRET_NAME.search(name) and not name.startswith(("/", ".")):
            arg = f"{name}={HIDDEN}"
        elif n and args[n - 1].startswith("-") and "=" not in args[n - 1] and SECRET_NAME.search(args[n - 1]):
            arg = HIDDEN
        # a password, not a port: mitmproxy's "reverse:http://127.0.0.1:8090@9082" is a host:port, then where it listens
        out.append(re.sub(r"(://[^:/@\s]+:)(?!\d+@)[^@/\s]+@", rf"\g<1>{HIDDEN}@", arg))
    return out


#### [where a process lives] ####
def place(pid: int, proc: Path = PROC) -> dict:
    """Where a process runs: {kind: host | container | vm, how: a sentence, pid, user, unit or container, command}."""
    out = {"kind": "host", "how": "on this machine", "pid": pid, "user": _user(pid, proc), "command": command(pid, proc)}
    if any(n.startswith(VM_PROGRAMS) for n in names(pid, proc)):
        return {**out, "kind": "vm", "how": f"a virtual machine ({sorted(names(pid, proc))[0]})"}
    group = (_read(proc / str(pid) / "cgroup") or "").strip().splitlines()
    path = group[-1].split(":", 2)[-1] if group else ""
    for pattern, engine in CONTAINER_GROUPS:
        found = pattern.search(path)
        if found:
            return {**out, "kind": "container", "how": f"{engine} container {found.group(1)[:12]}", "engine": engine,
                    "container": found.group(1)[:12]}
    unit = re.search(r"([\w@.\\-]+)\.service$", path)
    if unit and "/user.slice/" not in path and not path.startswith("/user.slice"):
        return {**out, "how": f"system service {unit.group(1)}", "unit": f"{unit.group(1)}.service"}
    if unit:
        return {**out, "how": f"user service {unit.group(1)}", "unit": f"{unit.group(1)}.service"}
    return {**out, "how": "started from a session"}


def _forwarder(port: int, pids: list[int], proc: Path = PROC) -> dict | None:
    """What forwards `port` of this machine into a container or a virtual machine, from its command line: Docker's
    docker-proxy (-host-port P -container-ip A -container-port Q), Podman's rootlessport, a VM's port forward
    (qemu hostfwd=tcp::P-:Q)."""
    for pid in pids:
        args = _cmdline(pid, proc)
        if not args:
            continue
        program = PurePath(args[0]).name
        if program == "docker-proxy" and _option(args, "-host-port") == str(port):
            return {"kind": "container", "engine": "Docker", "pid": pid, "ip": _option(args, "-container-ip"),
                    "inner_port": _option(args, "-container-port")}
        if program in ("rootlessport", "conmon") and f":{port}" in " ".join(args):
            return {"kind": "container", "engine": "Podman", "pid": pid}
        if program.startswith(VM_PROGRAMS):
            found = re.search(rf"hostfwd=tcp:[^:,]*:{port}-[^:,]*:(\d+)", " ".join(args))
            if found:
                return {"kind": "vm", "engine": program, "pid": pid, "inner_port": found.group(1)}
    return None


def _by_name(programs: tuple[str, ...], pids: list[int], proc: Path = PROC) -> list[int]:
    return [pid for pid in pids if programs and names(pid, proc) & set(programs)]


def locate(port: int, sockets: list[tuple[str, int]], programs: tuple[str, ...], proc: Path = PROC) -> dict | None:
    """Where the program listening on `port` lives: the process holding the socket when it is readable; else what forwards
    the port (a container, a VM), and the program's process inside; else a process running under the program's name.
    None when nothing says."""
    pids = _pids(proc)
    owners = socket_owners({inode for _, inode in sockets}, proc)
    if owners:
        pid = next(iter(owners.values()))
        found = place(pid, proc)
        return {**found, "found_by": "the process holding the port"}
    forward = _forwarder(port, pids, proc)
    inside = _by_name(programs, pids, proc)
    if forward:
        for pid in inside:  # the program's process in that container or VM
            where = place(pid, proc)
            if where["kind"] == forward["kind"]:
                return {**where, "forwarded": forward, "found_by": f"{forward['engine']} forwarding the port"}
        how = (f"{forward['engine']} container" if forward["kind"] == "container" else f"a virtual machine ({forward['engine']})")
        return {"kind": forward["kind"], "how": how + (f" at {forward['ip']}" if forward.get("ip") else ""), "pid": None,
                "user": None, "forwarded": forward, "found_by": f"{forward['engine']} forwarding the port"}
    for pid in inside:
        return {**place(pid, proc), "found_by": "a process with its name (the port's owner is not readable)"}
    return None


#### [the programs] ####
def _connects(port: int) -> bool:
    """Something accepts a connection on 127.0.0.1:port (a port forwarded by the firewall has no listening socket)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def program(server: LocalServer, port: int, sockets: dict[int, list[tuple[str, int]]] | None = None,
            proc: Path = PROC, ask=local_json, find=which) -> dict:
    """One program behind a listener as System › Running shows it: state (running: it answers on its health path;
    unhealthy: something holds the port but does not answer so; stopped: nothing there), where it listens, its version,
    where it runs, and whether it is on this machine at all (`installed`: it answers, holds its port, a process of it
    runs, or its program is on the PATH). The pages leave out a program that is not installed: nothing to show of it.
    find: a program's name -> its path on the PATH, or None (shutil.which)."""
    sockets = listeners(proc) if sockets is None else sockets
    here = sockets.get(port, [])
    binds = sorted({shown_bind(a) for a, _ in here})
    holds = bool(here) or _connects(port)
    answer = ask(f"http://127.0.0.1:{port}{server.health}") if holds else None
    answers = answer is not None
    out = {"id": server.id, "name": server.name, "program": server.program, "kind": server.kind, "port": port,
           "binds": binds, "exposed": any(not loopback(a) for a, _ in here),
           "state": "running" if answers else "unhealthy" if holds else "stopped",
           "version": answer.get("version") if isinstance(answer, dict) and isinstance(answer.get("version"), str) else None,
           "where": None, "health": server.health}
    if holds or answers:
        out["where"] = locate(port, here, server.processes, proc)
    else:
        running = _by_name(server.processes, _pids(proc), proc)
        if running:  # its process runs, on another port than the one LucidIA expects
            out["where"] = {**place(running[0], proc), "found_by": "a process with its name"}
            out["note"] = f"its process runs, but nothing answers on :{port}: it may listen on another port (settings › proxy)"
    out["installed"] = holds or answers or out["where"] is not None or any(find(n) for n in server.processes)
    return out


def remote(server: LocalServer, host: str, port: int, ask=None) -> dict:
    """A program on another machine: only what its API answers (its health path). Nothing of its process is readable
    from here: no command line, no container, no pid."""
    from .base import program_json
    ask = ask or (lambda url: program_json(url)[1])
    shown = f"[{host}]" if ":" in host else host
    answer = ask(f"http://{shown}:{port}{server.health}")
    return {"id": server.id, "name": server.name, "program": server.program, "kind": server.kind, "port": port,
            "host": host, "binds": [host], "exposed": False, "state": "running" if answer is not None else "stopped",
            "version": answer.get("version") if isinstance(answer, dict) and isinstance(answer.get("version"), str) else None,
            "where": {"kind": "remote", "how": f"remote call to {host}", "pid": None, "host": host,
                      "found_by": "its address in the settings: its process is not readable from here"},
            "health": server.health, "installed": True}  # set to another machine in the settings: the owner says it is there


def programs(opts: dict) -> list[dict]:
    """Every program behind a listener, at the address and port the proxy's options send it to: on this machine, read
    from /proc; on another one, from its API only."""
    sockets = listeners()
    out = []
    for s in LOCAL_SERVERS:
        host = target_host(s, opts)
        out.append(program(s, int(opts[s.target_key]), sockets) if is_this_machine(host) else remote(s, host, int(opts[s.target_key])))
    return out


def lucidia(services: list[dict]) -> list[dict]:
    """LucidIA's own programs (core/services.py: status_all), with where each listens and runs."""
    sockets = listeners()
    out = []
    for s in services:
        ports = []
        if s.get("options") and s["name"] == "proxy":
            from ...capture.mitm import manager
            from ...parsers.local_server import enabled
            o = s["options"]
            if manager.forward_on(o):
                ports.append({"what": "forward", "port": int(o["forward_port"])})
            ports += [{"what": srv.name, "port": int(o[srv.port_key])} for srv in LOCAL_SERVERS if enabled(srv, o)]
            if o.get("web"):
                ports.append({"what": "mitmweb", "port": int(o["web_port"])})
        elif s.get("options") and s["name"] == "dashboard":
            ports.append({"what": "pages", "port": int(s["options"]["port"])})
        for p in ports:
            p["binds"] = sorted({shown_bind(a) for a, _ in sockets.get(p["port"], [])})
            p["open"] = bool(p["binds"])
        out.append({"id": s["name"], "name": s["name"], "title": s["title"], "state": s["state"], "pid": s["pid"],
                    "since": s["since"], "ports": ports, "where": place(s["pid"]) if s["pid"] and s["state"] != "dead" else None})
    return out
