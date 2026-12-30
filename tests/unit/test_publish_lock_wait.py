"""A publisher's wait between tries of its fields' locks stays within the cap at any try count.

A publisher can retry for over an hour behind held field locks; uncapped, ``0.5 * 2 ** tries``
overflows a float at try 1,024, about 85 minutes in, and would fail a finished difference.
"""

from __future__ import annotations

import importlib

# The package re-exports the function ``publish`` under the module's name.
publisher = importlib.import_module("rapidpipe.foundation.publish")


def test_the_wait_stays_within_the_cap_at_any_try():
    for tries in (0, 1, 5, 1023, 1024, 100_000):
        assert 0 <= publisher.lock_wait(tries) <= publisher.LOCK_RETRY_CAP_S


def test_the_first_wait_is_within_the_initial_wait():
    assert all(publisher.lock_wait(0) <= publisher.LOCK_RETRY_INITIAL_S for _ in range(100))
