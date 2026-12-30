"""Stage entrypoints: one module per stage, each exporting ``run(job)``.

The stages are ``import``, ``intake``, ``psf``, ``reference``,
``difference`` and ``packet``; ``job local`` and ``job run`` call their
``run(job)`` with a :class:`rapidpipe.foundation.local.JobContext`. The
difference job also associates its own sources with the objects. A stage
module may import ``rapidpipe.products``, ``rapidpipe.db``,
``rapidpipe.foundation`` and ``rapidpipe.science``, but never another stage
module, ``rapidpipe.launch`` or ``rapidpipe.cli``.
"""
