"""Stops addresses typed into the settings from reaching the server's own network."""
from __future__ import annotations

import ipaddress
import socket


def _is_internal_ip(raw: str) -> bool:
    ip = ipaddress.ip_address(raw.split("%")[0])
    return (
        not ip.is_global  # also catches ranges is_private misses, such as 100.64.0.0/10
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def is_internal_host(host: str, port: int) -> bool:
    """Whether a host is, or resolves to, a private, loopback or metadata address. Blocks on DNS."""
    cleaned = host.strip().rstrip(".").lower()
    if cleaned == "localhost" or cleaned.endswith((".local", ".internal", ".localhost", ".localdomain")):
        return True
    try:
        return _is_internal_ip(cleaned)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(cleaned, port, type=socket.SOCK_STREAM)
    except OSError:
        return False  # unknown host: the connection itself will fail
    return any(_is_internal_ip(str(info[4][0])) for info in infos)
