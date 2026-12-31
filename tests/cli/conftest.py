"""The foundation database fixtures, shared with tests/db: these tests commit, on a local database only."""

from tests.db.conftest import connect, only_a_local_database  # noqa: F401
