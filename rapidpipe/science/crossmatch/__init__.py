"""The cross-match's science: exposure ordering, object ids and the matcher.

- ``catalog``: the ascending-MJD exposure order and a new object's id.
- ``memory``: the in-memory matcher the ``difference`` stage runs, q3c's
  all-within-radius test over a catalog held in memory.
- ``xsources``: the same matcher over a difference job's xsources.

This subpackage imports nothing from ``rapidpipe.stages``, ``launch`` or
``cli`` (stage contract, dependency direction), and does no database I/O.
"""
