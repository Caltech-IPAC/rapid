"""The load's science: the ``sources`` rows of a PSF-fit catalog and their derivations.

- ``catalogs``: one sign's joined Photutils PSF-fit catalog as ``sources``
  rows: the fit-position bounds, the prefilter and the cap, and per source
  the level-6 and level-9 HEALPix indexes and the Roman tessellation id.

This subpackage imports nothing from ``rapidpipe.stages``, ``launch`` or
``cli`` (stage contract, dependency direction), and does no database I/O.
"""
