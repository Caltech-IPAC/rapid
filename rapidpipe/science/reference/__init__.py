"""The reference stage's science: a field's coadd, its catalogs, measurements and grade.

- :mod:`.prep` -- per-frame reformat, DN/s, zero-point and pixel-area
  scaling and the uncertainty image; the awaicgen list files.
- :mod:`.awaicgen` -- the mosaic geometry and awaicgen's command line.
- :mod:`.catalog` -- SExtractor on the mosaic and the FWHM statistics.
- :mod:`.measure` -- ``cov5percent`` and the refimmeta measurements.
- :mod:`.psfcat` -- the Photutils PSF-fit catalog and the limiting magnitudes.
- :mod:`.infobits` -- the quality bits and the status.
- :mod:`.header` -- the header stamp.

SExtractor's command line, catalog parsing and the clipped statistics are
the difference package's.

Imports nothing from ``rapidpipe`` outside ``rapidpipe.science`` and
``rapidpipe.products`` (stage contract, dependency direction).
"""
