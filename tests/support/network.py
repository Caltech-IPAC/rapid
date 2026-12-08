"""Every way out of the process refused, for a test that a job path contacts no outside host."""

from __future__ import annotations

import socket
import urllib.request


def refuse_network(monkeypatch) -> list[tuple]:
    """Refuse ``urlopen`` and every socket connection; returns the attempts made, for the test to find empty.

    An attempt raises ``AssertionError``, and is kept as well, because the
    code under test may catch what a refused request raises. One call is
    no attempt: ``urlopen("")``, which the ``crds`` library makes when it
    is imported (asdf imports it to read a Roman file); it names no host
    and raises ``ValueError`` here as it does unpatched.
    """
    attempts: list[tuple] = []

    def refuse(what: str):
        def refused(*args, **kwargs):
            if what == "urlopen" and args and args[0] == "":
                raise ValueError("unknown url type: ''")
            attempts.append((what, *(str(getattr(a, "full_url", a)) for a in args[:1])))
            raise AssertionError(f"an outside request was attempted: {attempts[-1]}")
        return refused

    monkeypatch.setattr(urllib.request, "urlopen", refuse("urlopen"))
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", refuse("open"))
    monkeypatch.setattr(socket.socket, "connect", refuse("connect"))
    monkeypatch.setattr(socket, "create_connection", refuse("create_connection"))
    return attempts
