"""The difference stage's science, one module per step.

External tools (SExtractor, SWarp, bkgest, ZOGY's ``py_zogy.py``, SFFT)
are run by subprocess through :class:`~rapidpipe.science.difference.tools.ToolRunner`,
which tests replace with a fake. Every tool runs with the stage's work
directory as its current directory and is given bare file names, which
SFFT's ``./`` prefix and SWarp's ``.head`` lookup rely on.

The step modules, in the order the stage runs them:

- ``statistics``: clipped image statistics.
- ``reformat``: reformat the delivered image, its uncertainty and its DQ flag image.
- ``sextractor``: SExtractor command line, catalog parsing, FWHM, SFFT detection overrides.
- ``fwhm``: the point-source FWHM of a SExtractor catalog.
- ``resample``: SIP to PV, and SWarp of the reference bundle onto the science grid.
- ``psf``: PSF normalisation and transposition.
- ``rendered``: a reference rendered for the frame, in place of the resampled coadd.
- ``background``: bkgest background subtraction of the science image and the resampled reference.
- ``refpsf``: the reference PSF, measured from the resampled reference's stars.
- ``gainmatch``: gain matching and the reference-to-science offsets.
- ``repair``: NaN replacement and restoration, extreme-artifact repair.
- ``offsets``: the subpixel offset applied to the reference.
- ``zogy``: ZOGY's noise arguments and command line.
- ``masking``: coverage-map masking of difference images.
- ``uncertainty``: the difference-image uncertainty image.
- ``psfcat``: the Photutils PSF-fit catalog.
- ``sfft``: the SFFT command line.
- ``columns``: the pixel columns of a difference-image catalog.
- ``realbogus``: the real/bogus score of a difference-image catalog.
- ``xsources``: the SFFT difference's SExtractor sources, with their extra columns.
- ``naive``: the naive subtraction diagnostic.
- ``noise``: the difference image's noise correlation.
- ``metrics``: the difference job's quality numbers.
- ``fitsops``: FITS image utilities several steps share (scale).
- ``tools``: the external-tool runner.

This subpackage imports nothing from ``rapidpipe.stages``, ``launch`` or
``cli`` (stage contract, dependency direction).
"""
