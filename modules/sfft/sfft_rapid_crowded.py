#! /usr/bin/env python

import os
import numpy as np

from astropy.io import fits, ascii
from astropy.stats import sigma_clipped_stats
from astropy.convolution import convolve_fft
from scipy.ndimage import distance_transform_edt

from sfft.utils.pyAstroMatic.PYSEx import PY_SEx
from sfft.CustomizedPacket import Customized_Packet
from sfft.utils.SFFTSolutionReader import Realize_MatchingKernel
from sfft.utils.DeCorrelationCalculator import DeCorrelation_Calculator

# rapid: the subtraction pass without its two (2*GKerHW+1, N0, N1) kernel-phase stacks, same pixels
# (memory-diet: SFFT's subtraction 14,596 -> 1,965 MiB of anon on a 4089 x 4089 frame, the job 15,014 -> 6,238).
import sfft_lowmem
sfft_lowmem.install()

#SFFT kernel-fitting settings, should include these in a config file eventually
ForceConv = 'REF'
GKerHW = 9
KerPolyOrder=0  #polynomial order for kernel spatial variation, SN PIT currently using KerPolyOrder=2
BGPolyOrder=0   #polynomial order for background spatial variation
ConstPhotRatio=True  #use constant photometric ratio for kernel fitting
#backend for SFFT
backend = 'Numpy'  #use Numpy or CUDA for SFFT
cudadevice = '0'  #CUDA device to use for SFFT
nCPUthreads = 8  #number of CPU threads to use for SFFT
verbose = 0  #verbosity level for SFFT (0=quiet, 1=normal, 2=full)
#exit code when the masks leave no pixel to fit; rapidpipe/science/difference/sfft.py names it to the job
NO_FIT_PIXELS_EXIT = 4

#sfft functions
def bkg_mask(image, use_segm=True, run_sextractor=True, segm_image=None, bsmask=True, bsmask_cat=None, sat_value=1e6, satmask_radius1=30.0, satmask_radius2=45.0, npix_seg2=4000.0,  bsmask_value=1e6, bsmask_radius=100.0, bsmask_isoarea=None, bsmask_isofactor=2.0):
    """
    Create detection mask for sfft to mask background/noise pixels. By default this runs SExtractor using the wrapper within sfft to generate a segmentation image.
    To DO: could implement input Sextractor parameters.

    Parameters
    ----------
    image (str) : Path to input image file.
    use_segm (bool) : If True, use segmentation image to define background pixels. Otherwise, background pixels are not masked.
    run_sextractor (bool) : If True, run SExtractor to generate segmentation image. If False, use provided segmentation image.
    segm_image (str) : Path to segmentation image file. Generated on-the-fly if run_sextractor is True.
    bsmask (bool) : If True, mask bright stars in the image.
    bsmask_cat (str) : Path to S-Extractor catalog for bright star masking. If None, mask bright stars based on pixel values (slow).
    sat_value (float) : Saturation value above which sources are masked. Large default value effectively disables saturation masking if not explicitly set.
    sat_mask_radius1 (float) : Minumum radius around saturated sources to mask.
    sat_mask_radius2 (float) : Larger radius around severely saturated sources to mask.
    npix_seg2 (float) : Area in pixels in segmentation image corresponding to sat_maskradius2, used for scaling.
    bsmask_value (float) : Value above which pixels are considered bright stars.
    bsmask_radius (float) : Radius around bright stars to mask.
    bsmask_isoarea (float) : If set (catalog masking only), also mask sources with ISOAREA_IMAGE >= this, and give every
        masked source the radius max(bsmask_radius, bsmask_isofactor * sqrt(ISOAREA_IMAGE / pi)).  For stars whose
        saturated core is missing, FLUX_MAX does not reflect their brightness but their isophotal area does.
    bsmask_isofactor (float) : Radius in units of the source's isophotal equivalent radius; see bsmask_isoarea.

    Returns
    -------
    bkg_mask (ndarray) : Background mask (and bright/saturated star mask) for image. 1 for masked pixels, 0 for unmasked pixels (i.e., those used in sfft kernel fitting).
    """

    with fits.open(image) as hdu:
        hdudata = hdu[0].data.copy()
    #indices for masking
    Y, X = np.indices(hdudata.shape)

    if use_segm:
        if run_sextractor:
            source_ext_params = ['X_IMAGE', 'Y_IMAGE', 'FLUX_AUTO', 'FLUXERR_AUTO', 'MAG_AUTO', 'MAGERR_AUTO', 'FLAGS', \
            'FLUX_RADIUS', 'FWHM_IMAGE', 'A_IMAGE', 'B_IMAGE', 'KRON_RADIUS', 'THETA_IMAGE', 'SNR_WIN', 'ISOAREA_IMAGE', 'FLUX_MAX']

            scatalog = PY_SEx.PS(FITS_obj=image, SExParam=source_ext_params, GAIN_KEY='GAIN', SATUR_KEY='SATURATE', \
                                BACK_TYPE='MANUAL', BACK_VALUE=0.0, BACK_SIZE=64, BACK_FILTERSIZE=3, DETECT_THRESH=1.5, \
                                DETECT_MINAREA=5, DETECT_MAXAREA=0, DEBLEND_MINCONT=0.001, BACKPHOTO_TYPE='LOCAL', \
                                CHECKIMAGE_TYPE='SEGMENTATION', AddRD=True, ONLY_FLAGS=None, XBoundary=0.0, YBoundary=0.0, \
                                MDIR=None, VERBOSE_LEVEL=1)[1][0]
            segm_imdata = scatalog.T
            #write out the segmentation image, if name provided and doesn't already exist
            if (segm_image is not None) and (not os.path.exists(segm_image)):
                with fits.open(image) as hdu:
                    hdu[0].data = segm_imdata
                    hdu.writeto(segm_image)
        else:
            segm_imdata = fits.getdata(segm_image)

        bkg_mask = (segm_imdata == 0)
    else:
        bkg_mask = np.logical_not(np.isfinite(fits.getdata(image, ext=0)))

    #bright star masking, include separate method for saturated sources
    if bsmask:
        hdudata[bkg_mask] = 0.0

        #bright pixels are grown into discs of radius bsmask_radius with a distance transform: the same disc as
        #binary_dilation with a circular footprint, which at a 100 px radius takes hours on a 4088 x 4088 frame

        if bsmask_cat is not None:
            bscat = ascii.read(bsmask_cat)

            xcol = 'XWIN_IMAGE' if 'XWIN_IMAGE' in bscat.colnames else 'X_IMAGE'
            ycol = 'YWIN_IMAGE' if 'YWIN_IMAGE' in bscat.colnames else 'Y_IMAGE'

            #first deal with saturated sources
            sat_sources = bscat[bscat['FLUX_MAX'] >= sat_value]
            for source in sat_sources:
                #scale based on "size" of source measured by sextrator
                source_mask_radius = satmask_radius1 + (satmask_radius2 - satmask_radius1)/(np.sqrt(npix_seg2) - 1) * (np.sqrt(source['ISOAREA_IMAGE']) - 1)
                #mask all pixels within radius
                pix_dist =  np.sqrt((X - source[xcol] + 1)**2 + (Y - source[ycol] + 1)**2)
                sat_mask = pix_dist <= source_mask_radius
                bkg_mask[sat_mask] = 1

            #now mask addtional bright sources below saturation
            bright = bscat['FLUX_MAX'] >= bsmask_value
            if bsmask_isoarea is not None:
                bright |= bscat['ISOAREA_IMAGE'] >= bsmask_isoarea
            bright_sources = bscat[(bscat['FLUX_MAX'] < sat_value) & bright]
            for source in bright_sources:
                pix_dist = np.sqrt((X - source[xcol] + 1)**2 + (Y - source[ycol] + 1)**2)
                radius = bsmask_radius
                if bsmask_isoarea is not None:
                    radius = max(bsmask_radius, bsmask_isofactor * np.sqrt(source['ISOAREA_IMAGE'] / np.pi))
                bs_mask = pix_dist <= radius
                bkg_mask[bs_mask] = 1

            #final check: catch any bright pixels missed by catalog masking (e.g. saturated sources not well-characterised by sextractor)
            #zero already-masked pixels so only genuinely unmasked bright pixels are caught
            hdudata[bkg_mask] = 0.0
            bright_pix_mask = hdudata >= bsmask_value
            if bright_pix_mask.any():
                bkg_mask[distance_transform_edt(~bright_pix_mask) <= bsmask_radius] = 1

        else:
            #mask bright pixels, grown by bsmask_radius
            bright_pix_mask = hdudata >= bsmask_value
            if bright_pix_mask.any():
                bkg_mask[distance_transform_edt(~bright_pix_mask) <= bsmask_radius] = 1

    return bkg_mask

def zero_mask(scidata, refdata, zero_margin):
    """
    Mask pixels that are exactly 0 in either image, and those within zero_margin pixels of one.

    Parameters
    ----------
    scidata (ndarray) : Science image pixels, NaNs filled with 0 upstream.
    refdata (ndarray) : Reference image pixels, NaNs filled with 0 upstream.
    zero_margin (float) : Distance in pixels from a zero pixel within which pixels are also masked.

    Returns
    -------
    mask (ndarray) : Boolean mask, True for pixels left out of the kernel fit.
    """
    zeros = (scidata == 0) | (refdata == 0)
    #with no zero pixel distance_transform_edt measures from outside the frame and would mask a corner
    if not zeros.any():
        return np.zeros(zeros.shape, dtype=bool)
    return distance_transform_edt(~zeros) <= zero_margin

def require_fit_pixels(bkgmask):
    """
    Exit with NO_FIT_PIXELS_EXIT when the mask covers the whole frame: SFFT would be given two images of
    zeros and fail in its solve with "Singular matrix".

    Parameters
    ----------
    bkgmask (ndarray) : Combined mask, True for pixels left out of the kernel fit.
    """
    if bkgmask.all():
        print('the masks cover the whole frame, so no pixel is left for the kernel fit', flush=True)
        raise SystemExit(NO_FIT_PIXELS_EXIT)

def run_sfft_rapid(sciim, refim, mask_image, crossconv=False, scipsf=None,  refpsf=None, scibkgsig=None, refbkgsig=None, \
                   ForceConv='REF', GKerHW=9, KerPolyOrder=0, BGPolyOrder=0, \
                   ConstPhotRatio=True, backend='Numpy', cudadevice='0', nCPUthreads=8, outlabel='sfft', verbose=0):
    """
    Run sfft kernel fitting and subtraction on an input science and reference image, with optional psf-crossconvolution and noise decorrelation.
    This function currently only works for the Numpy (CPU) backend of sfft.
    The input images are assumed to be astrometricaly aligned and registered.
    The output is a difference image (with optional cross-convoled and decorrelated diff images) and the matching kernel solution.

    Parameters
    ----------
    sciim (str) : Path to input science image file. Input to SFFT.
    refim (str) : Path to input reference image file. Input to SFFT.
    mask_image (str) : Path to background pixel mask image. Input to SFFT. Defines the pixels in the image used for kernel fitting.
    crossconv (bool) : If True, use PSF cross-convolution prior to subtraction. Default is False.
    scipsf (str) : Path to PSF image for science image. Required if cross-convolution is used.
    refpsf (str) : Path to PSF image for reference image. Required if cross-convolution is used.
    scibkgsig (float) : Background noise estimate for science image. Required if cross-convolution is used.
    refbkgsig (float) : Background noise estimate for reference image. Required if cross-convolution is used.
    ForceConv (str) : Which image to convovle. Default is 'REF'. Options are 'REF' or 'SCI'.
    GKerHW (int) : Half-width of the kernel. Default is 9.
    KerPolyOrder (int) : Polynomial order for kernel spatial variation. Default is 0.
    BGPolyOrder (int) : Polynomial order for background spatial variation. Default is 0.
    ConstPhotRatio (bool) : Use constant photometric ratio for kernel fitting. Default is True.
    backend (str) : Backend for SFFT. Default is 'Numpy'. Options are 'Numpy' or 'CUDA'.
    cudadevice (str) : CUDA device to use for SFFT. Default is '0'.
    nCPUthreads (int) : Number of CPU threads to use for SFFT. Default is 8.
    outlabel (str) : Label for output file names. Default is 'sfft'.
    verbose (int) : Verbosity level for SFFT. Default is 0. Options are 0 (quiet), 1 (normal), or 2 (full).

    Returns
    -------
    diff (str) : Path to difference image file.
    dcdiff (str) : Path to decorrelated difference image file. Only returned if crossconv is True.
    soln (str) : Path to matching-kernel solution file.
    diffpsf (str or None) : Path to diff image PSF file. If crossconv is True, this is the decorrelated diff PSF
        (sci_PSF ⊗ ref_PSF ⊗ DCKer). If crossconv is False, this is the sci PSF written to a new file, or None
        if scipsf was not provided.
    """

    #read in the image data
    #Lei's sfft code and examples takes the transpose of the data, so we do that too to avoid confusion
    scidata = fits.getdata(sciim).T
    refdata = fits.getdata(refim).T

    #read in the background pixel mask for sfft
    bkgmask = (fits.getdata(mask_image).T).astype(np.bool_)

    #do an intial PSF cross-convolution
    if crossconv:
        #psf1 and psf2 requried in this case
        scipsfdata = fits.getdata(scipsf).T
        refpsfdata = fits.getdata(refpsf).T

        #do the cross-convolution
        scidata_convd = convolve_fft(scidata, refpsfdata, boundary='fill', \
                                     nan_treatment='fill', fill_value=0.0, normalize_kernel=True)
        refdata_convd = convolve_fft(refdata, scipsfdata, boundary='fill', \
                                     nan_treatment='fill', fill_value=0.0, normalize_kernel=True)

        #use the cross-convolved images as inputs to sfft
        insciim = sciim.replace('.fits','_cconv.fits')
        inrefim = refim.replace('.fits','_cconv.fits')

        #write out cross-convolved images
        with fits.open(sciim) as scihdu:
            scihdu[0].data = scidata_convd.T
            scihdu.writeto(insciim, overwrite=True)
        with fits.open(refim) as refhdu:
            refhdu[0].data = refdata_convd.T
            refhdu.writeto(inrefim, overwrite=True)

        #work on convolved data
        scidata = scidata_convd
        refdata = refdata_convd

        #setup the names of the outputs
        diff = os.path.join(os.path.dirname(sciim), f"{outlabel}diffimage_cconv_masked.fits")
        soln = os.path.join(os.path.dirname(sciim), f"{outlabel}soln_cconv.fits")
        dcdiffpsf = os.path.join(os.path.dirname(sciim), f"{outlabel}diffpsf_dconv.fits")

    else:
        insciim = sciim  #input images to sfft are just the original images
        inrefim = refim

        #setup the names of the outputs
        diff = os.path.join(os.path.dirname(sciim), f"{outlabel}diffimage_masked.fits")
        soln = os.path.join(os.path.dirname(sciim), f"{outlabel}soln.fits")
        diffpsf = os.path.join(os.path.dirname(sciim), f"{outlabel}diffpsf.fits") if scipsf is not None else None

    sciimagebase = insciim.split('.fits')[0]
    refimagebase = inrefim.split('.fits')[0]

    #bkg masked images for kernel fitting.
    sci_masked = f"{sciimagebase}_bkgmasked.fits"
    ref_masked = f"{refimagebase}_bkgmasked.fits"

    #make the masked images
    for image,masked in zip([insciim,inrefim], [sci_masked,ref_masked]):
        with fits.open(image) as hdu:
            hdudata = hdu[0].data.T
            hdudata[bkgmask] = 0.0
            hdu[0].data = hdudata.T
            hdu.writeto(masked, overwrite=True)

    #run sfft
    Customized_Packet.CP(FITS_REF=inrefim, FITS_SCI=insciim, FITS_mREF=ref_masked, FITS_mSCI=sci_masked, \
                        ForceConv=ForceConv, GKerHW=GKerHW, FITS_DIFF=diff, FITS_Solution=soln, \
                        KerPolyOrder=KerPolyOrder, BGPolyOrder=BGPolyOrder, ConstPhotRatio=ConstPhotRatio, \
                        BACKEND_4SUBTRACT=backend, CUDA_DEVICE_4SUBTRACT=cudadevice, \
                        NUM_CPU_THREADS_4SUBTRACT=nCPUthreads, VERBOSE_LEVEL=verbose)

    #if cross-convolution is used, we need to do a decorrelation step
    if crossconv:
        N0, N1 = scidata.shape
        #get the matching kernel solution for the center of the image to derive decorrelation kernel.
        #could implement the decorrelation on image subsections if spatially varying kernels are used.
        XY_q = np.array([[N0/2. + 0.5, N1/2. + 0.5]])
        MKerStack = Realize_MatchingKernel(XY_q).FromFITS(FITS_Solution=soln)
        MK_Fin = MKerStack[0]

        #calculate the decorrelation kernel, based on the input psfs and background noise
        #MK_JLst: kernel for the sci image, i.e. the ref psf
        #SkySig_JLst: background noise for the sci image
        #MK_ILst: kernel for the ref image, i.e. the sci psf
        #SkySig_ILst: background noise for the ref image
        #MK_Fin: the final kernel solution from sfft
        DCKer = DeCorrelation_Calculator.DCC(MK_JLst=[refpsfdata], SkySig_JLst=[scibkgsig], \
                                             MK_ILst=[scipsfdata], SkySig_ILst=[refbkgsig], MK_Fin=MK_Fin, \
                                             KERatio=2.0, VERBOSE_LEVEL=verbose)

        #run the decorrelation on the difference image
        diffdata = fits.getdata(diff, ext=0).T
        dcdiffdata = convolve_fft(diffdata, DCKer, boundary='fill', \
                                  nan_treatment='fill', fill_value=0.0, normalize_kernel=True,
                                  preserve_nan=True)

        #write out the decorrelated difference image
        dcdiff = diff.replace("cconv", "dconv")
        with fits.open(diff) as diffhdu:
            diffhdu[0].data = dcdiffdata.T
            diffhdu.writeto(dcdiff, overwrite=True)

        #compute the decorrelated diff image PSF: sci_PSF ⊗ ref_PSF ⊗ DCKer
        #DCKer already incorporates MK_Fin (passed to DeCorrelation_Calculator.DCC above)
        cross_psf = convolve_fft(scipsfdata, refpsfdata, boundary='fill',
                                 nan_treatment='fill', fill_value=0.0, normalize_kernel=True)
        dc_diffpsf_data = convolve_fft(cross_psf, DCKer, boundary='fill',
                                       nan_treatment='fill', fill_value=0.0, normalize_kernel=True)
        dc_diffpsf_data /= dc_diffpsf_data.sum()
        with fits.open(scipsf) as psfhdu:
            psfhdu[0].data = dc_diffpsf_data.T
            psfhdu.writeto(dcdiffpsf, overwrite=True)

        return diff, dcdiff, soln, dcdiffpsf

    else:
        #diff PSF = sci PSF when crossconv is not used (ref is convolved to match sci)
        if scipsf is not None:
            with fits.open(scipsf) as psfhdu:
                psfhdu.writeto(diffpsf, overwrite=True)
        return diff, soln, diffpsf

if __name__ == "__main__":
    #example usage with command line arguments
    import argparse

    parser = argparse.ArgumentParser(description="""
        Run SFFT subtraction using RAPID pipeline products.
        """)

    #Example recommended usage:
    #    For rimtimsim: no background masking, mask saturated stars based on SExtractor catalogs, no psf cross-convolution \n
    #    >>> python sfft_rapid_crowded.py bkg_subbed_science_image.fits awaicgen_output_mosaic_image_resampled_gainmatched.fits  --scicat bkg_subbed_science_image_scigainmatchsexcat.txt --refcat awaicgen_output_mosaic_image_resampled_refgainmatchsexcat.txt --satvalue 1750. --satmaskradius 30,45 --npixseg2 4000.
    #
    #    For OpenUniverse: background masking with segmentation images, psf cross-convolution, mask bright stars based on SExtractor catalogs
    #    >>> python sfft_rapid_crowded.py bkg_subbed_science_image.fits awaicgen_output_mosaic_image_resampled_gainmatched.fits --scisegm sfftscisegm.fits --refsegm sfftrefsegm.fits --scicat bkg_subbed_science_image_scigainmatchsexcat.txt --refcat awaicgen_output_mosaic_image_resampled_refgainmatchsexcat.txt --crossconv --scipsf WFI_SCA08_F158_PSF_DET_DIST_normalized.fits --refpsf refimage_psf_fid2.fits --bsmaskvalue 50. --bsmaskradius 100.
    #
    #Example usage for OpenUniverse to match 20250927 run:
    #    Background masking with segmentation images, psf cross-convolution, mask bright stars based on image pixel values
    #    >>> python sfft_rapid_crowded.py bkg_subbed_science_image.fits awaicgen_output_mosaic_image_resampled_gainmatched.fits --scisegm sfftscisegm.fits --refsegm sfftrefsegm.fits --crossconv --scipsf WFI_SCA08_F158_PSF_DET_DIST_normalized.fits --refpsf refimage_psf_fid2.fits --bsmaskvalue 50. --bsmaskradius 100.
    #

    parser.add_argument('scifile', help='path to input science image file. Input to SFFT.')
    parser.add_argument('reffile', help='path to input reference image file. Input to SFFT.')
    parser.add_argument('--scisegm', help='path to segmentation or detection image for science image. Generated on-the-fly if named file does not exist.')
    parser.add_argument('--refsegm', help='path to segmentation or detection image for reference image. Generated on-the-fly if named file does not exist.')
    parser.add_argument('--scicat', help='path to source catalog for science image for bright source masking', default=None)
    parser.add_argument('--refcat', help='path to source catalog for reference image for bright source masking', default=None)
    parser.add_argument('--refcovmap', help='reference coverage map for masking output', default=None)
    parser.add_argument('--skipcovmask', help='skip coverage masking of output diff images', action='store_true')
    parser.add_argument('--crossconv', help='use PSF cross-convolution', action='store_true')
    parser.add_argument('--scipsf', help='path to PSF image for science image. Required if cross-convolution is used.', default=None)
    parser.add_argument('--refpsf', help='path to PSF image for reference image. Required if cross-convolution is used.', default=None)
    parser.add_argument('--satvalue', help='saturation value for images, used to mask saturated pixels', type=float, default=1e6)
    parser.add_argument('--satmaskradius', help='saturation mask radius (in pixels) or two values for scaling based on source size, e.g. 30,45', type=str, default='0')
    parser.add_argument('--npixseg2', help='area in pixels in segmentation image corresponding to larger satmask radius for scaling', type=float, default=4000.)
    parser.add_argument('--bsmaskvalue', help='bright source mask value for images, used to mask bright source pixels', type=float, default=1e6)
    parser.add_argument('--bsmaskradius', help='bright source mask radius (in pixels)', type=float, default=0.)
    parser.add_argument('--bsmaskisoarea', help='with catalogs: also mask sources with ISOAREA_IMAGE >= this, with radius scaled by their isophotal size', type=float, default=None)
    parser.add_argument('--bsmaskisofactor', help='masking radius in units of the isophotal equivalent radius (see --bsmaskisoarea)', type=float, default=2.0)
    parser.add_argument('--zeromargin', help='leave out of the kernel fit pixels that are exactly 0 in either image (NaNs filled with 0 upstream) and those within this many pixels of one', type=float, default=None)
    parser.add_argument('--outlabel', help='label prefix for output file names', type=str, default='sfft')
    parser.add_argument('--forceconv', help='the image SFFT convolves; with SCI the difference has the PSF of the reference', choices=['REF', 'SCI'], default=ForceConv)
    parser.add_argument('--gkerhw', help='half-width of the matching kernel (in pixels)', type=int, default=GKerHW)
    parser.add_argument('--bgpolyorder', help='polynomial order of the differential background', type=int, default=BGPolyOrder)

    args = parser.parse_args()
    sciim = args.scifile
    refim = args.reffile
    scisegm = args.scisegm
    refsegm = args.refsegm
    scicat = args.scicat
    refcat = args.refcat
    refcovmap = args.refcovmap
    skipcovmask = args.skipcovmask
    crossconv = args.crossconv
    scipsf = args.scipsf
    refpsf = args.refpsf
    sat_value = args.satvalue
    satmask_radius = tuple(map(float, args.satmaskradius.split(',')))
    npix_seg2 = args.npixseg2
    bsmask_value = args.bsmaskvalue
    bsmask_radius = args.bsmaskradius
    outlabel = args.outlabel
    bsmask_isoarea = args.bsmaskisoarea
    bsmask_isofactor = args.bsmaskisofactor
    zero_margin = args.zeromargin
    ForceConv = args.forceconv
    GKerHW = args.gkerhw
    BGPolyOrder = args.bgpolyorder

    if crossconv and (scipsf is None or refpsf is None):
        parser.error('--scipsf and --refpsf are required when --crossconv is used')

    if len(satmask_radius) == 1:
        satmask_radius1 = satmask_radius[0]
        satmask_radius2 = satmask_radius[0]
    elif len(satmask_radius) == 2:
        satmask_radius1 = satmask_radius[0]
        satmask_radius2 = satmask_radius[1]
    else:
        parser.error('--satmaskradius must be one or two comma-separated values, e.g. 30 or 30,45')


    #logic for masking background pixels with segmentation images
    use_scisegm = scisegm is not None
    run_scisextractor = use_scisegm and not os.path.isfile(scisegm)

    sci_bkgmask = bkg_mask(sciim, use_segm=use_scisegm, run_sextractor=run_scisextractor, segm_image=scisegm, bsmask=True, bsmask_cat=scicat,
                           sat_value=sat_value, satmask_radius1=satmask_radius1, satmask_radius2=satmask_radius2, npix_seg2=npix_seg2,
                           bsmask_value=bsmask_value, bsmask_radius=bsmask_radius,
                           bsmask_isoarea=bsmask_isoarea, bsmask_isofactor=bsmask_isofactor)

    use_refsegm = refsegm is not None
    run_refsextractor = use_refsegm and not os.path.isfile(refsegm)

    ref_bkgmask = bkg_mask(refim, use_segm=use_refsegm, run_sextractor=run_refsextractor, segm_image=refsegm, bsmask=True, bsmask_cat=refcat,
                           sat_value=sat_value, satmask_radius1=satmask_radius1, satmask_radius2=satmask_radius2, npix_seg2=npix_seg2,
                           bsmask_value=bsmask_value, bsmask_radius=bsmask_radius,
                           bsmask_isoarea=bsmask_isoarea, bsmask_isofactor=bsmask_isofactor)

    if not skipcovmask:
        if (refcovmap is not None) and os.path.isfile(refcovmap):
            covmask = fits.getdata(refcovmap) == 0
        else:
            #fall back to masking zero-valued pixels in the reference image
            covmask = fits.getdata(refim) == 0

    #read in the image data to make the masks and get the background noise estimates if needed
    scidata = fits.getdata(sciim)
    refdata = fits.getdata(refim)

    #make the combined mask
    _nanmask = np.isnan(scidata) | np.isnan(refdata)
    #the pipeline fills NaNs (DQ-masked and saturated pixels) with 0 before SFFT, so they must be found as zeros;
    #left in, a zeroed saturated core against real reference flux dominates the kernel fit
    if zero_margin is not None:
        _nanmask |= zero_mask(scidata, refdata, zero_margin)
    _bkgmask = np.logical_or(sci_bkgmask,ref_bkgmask) #only include sources in both images
    bkgmask = np.logical_or(_nanmask, _bkgmask) #nans should be zeros for sfft masks
    require_fit_pixels(bkgmask)
    bkgmaskim = sciim.replace('.fits','_bkgmask.fits')
    with fits.open(sciim) as hdu:
        hdu[0].data = bkgmask.astype(np.int16)
        hdu.writeto(bkgmaskim, overwrite=True)

    #sigma clipped background std. dev. for background pixels
    if crossconv:
        bkg_fin_sci = bkgmask & np.isfinite(scidata)
        bkg_fin_ref = bkgmask & np.isfinite(refdata)
        if not np.any(bkg_fin_sci) or not np.any(bkg_fin_ref):
            raise ValueError('No finite background pixels found in combined mask — cannot estimate background noise for decorrelation. '
                             'Use segmentation images (--scisegm/--refsegm) to identify background pixels when crossconv is enabled.')
        scibkgsig = sigma_clipped_stats(scidata[bkg_fin_sci].flatten(), sigma=5.0)[2]
        refbkgsig = sigma_clipped_stats(refdata[bkg_fin_ref].flatten(), sigma=5.0)[2]

        #run sfft
        diff, dcdiff, soln, dcdiffpsf = run_sfft_rapid(sciim, refim, mask_image=bkgmaskim, crossconv=crossconv, scipsf=scipsf, refpsf=refpsf, \
                                            scibkgsig=scibkgsig, refbkgsig=refbkgsig, ForceConv=ForceConv, GKerHW=GKerHW, \
                                            KerPolyOrder=KerPolyOrder, BGPolyOrder=BGPolyOrder, ConstPhotRatio=ConstPhotRatio, \
                                            backend=backend, cudadevice=cudadevice, nCPUthreads=nCPUthreads, outlabel=outlabel)

        #mask 0 coverage pixels if dcdiff image
        if not skipcovmask:
            with fits.open(dcdiff) as hdu:
                hdudata = hdu[0].data
                hdudata[covmask] = np.nan
                hdu[0].data = hdudata
                hdu.writeto(dcdiff, overwrite=True)

    else:
        diff, soln, diffpsf = run_sfft_rapid(sciim, refim, mask_image=bkgmaskim, scipsf=scipsf, \
                                    ForceConv=ForceConv, GKerHW=GKerHW, \
                                    KerPolyOrder=KerPolyOrder, BGPolyOrder=BGPolyOrder, ConstPhotRatio=ConstPhotRatio, \
                                    backend=backend, cudadevice=cudadevice, nCPUthreads=nCPUthreads, outlabel=outlabel)

    #mask 0 coverage pixels if diff image
    if not skipcovmask:
        with fits.open(diff) as hdu:
            hdudata = hdu[0].data
            hdudata[covmask] = np.nan
            hdu[0].data = hdudata
            hdu.writeto(diff, overwrite=True)

