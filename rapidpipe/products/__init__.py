"""The storage layout and what the stages and the publisher share of the products.

Holds the storage layout beneath a run, the difference image's bits
(``diffimage.py``), the filter names (``filters.py``) and the pure spatial
derivations the stages and the publisher need (``spatial.py``). Above the leaf modules
(``exitcodes``, ``log``) it imports no other part
of ``rapidpipe`` (``tests/unit/test_dependency_direction.py``). Every
module but ``spatial.py`` and ``coverage.py`` imports only the standard
library at load; ``spatial.py`` also imports numpy, healpy and the Roman
tessellation in ``database.modules.utils`` (``roman_tessellation``,
``roman_tessellation_db.RomanTessellationClosedForm``), ``coverage.py``
those and astropy, and ``import rapidpipe.products`` loads neither module.
"""
