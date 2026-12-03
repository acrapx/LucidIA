# What the forward listener refuses to relay: a destination on this machine (loopback) or link-local (a cloud's metadata
# endpoint, 169.254.169.254). The harnesses reach this machine directly (NO_PROXY, core/connect.py): only a program
# using the proxy to reach what it could not reach otherwise asks for one. The reverse listeners are not concerned: each
# forwards to the program set for it. A name is checked as written, never resolved: one that resolves to this machine
# goes through, which the forward listener answering on 127.0.0.1 only (config.DEFAULT_FORWARD_HOST) makes harmless.
# Called by the addon (addon.py: server_connect), just before mitmproxy connects to the destination.
import ipaddress
import socket

FORWARD_MODE = "regular"  # mitmproxy's name of the forward listener's mode


#### [refused] ####
def refused(mode: str, host: str | None) -> str | None:
    """Why the proxy must not connect to `host` for a flow of a listener in this mode; None when it may."""
    if mode != FORWARD_MODE or not host:
        return None
    name = host.strip().strip("[]").rstrip(".").lower()
    if name == "localhost" or name.endswith(".localhost"):
        return f"{host} is this machine: not relayed by the forward listener"
    address = _address(name)
    if address is None:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_loopback or address.is_unspecified:
        return f"{host} is this machine: not relayed by the forward listener"
    if address.is_link_local:
        return f"{host} is link-local: not relayed by the forward listener"
    return None


def _address(name: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """The IP a name stands for, in any form the system's resolver reads: 127.0.0.1 and ::1, but also 127.1, 2130706433
    or 0x7f.1, which it takes for 127.0.0.1. None for a name."""
    try:
        return ipaddress.ip_address(name.split("%")[0])  # a zone (fe80::1%eth0) is not part of the address
    except ValueError:
        pass
    try:
        return ipaddress.IPv4Address(socket.inet_aton(name))
    except (OSError, ValueError):
        return None
