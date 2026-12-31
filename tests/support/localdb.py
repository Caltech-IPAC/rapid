"""Where the database-backed tests may connect: this machine, and nowhere else.

They empty tables, and a shell's ``PG*`` variables can name a real database.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Mapping


def _is_local(host: str) -> bool:
    if host.startswith(("/", "@")):      # a socket directory, or an abstract socket
        return True
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    return all(ipaddress.ip_address(address[0]).is_loopback for *_, address in found)


def refusal(environ: Mapping[str, str]) -> str | None:
    """Why the database tests may not run under ``environ``, or None where they may.

    libpq connects to ``PGHOSTADDR`` where it is set, whatever ``PGHOST``
    says; either may be a list, tried in turn; and a service
    (``PGSERVICE``) can supply an address of its own from a file. So every
    host named must be a socket path or have loopback addresses only, and a
    service is refused unread.
    """
    if not environ.get("PGHOST"):
        return "PGHOST is not set; database tests need a database"
    if environ.get("PGSERVICE"):
        return "PGSERVICE is set; the database tests empty tables and take no service, which can name any host"
    for variable in ("PGHOSTADDR", "PGHOST"):
        for host in filter(None, environ.get(variable, "").split(",")):
            if not _is_local(host.strip()):
                return (f"{variable} names {host.strip()}, which is not a loopback address or a socket path;"
                        " the database tests empty tables and run only against a local database")
    return None
