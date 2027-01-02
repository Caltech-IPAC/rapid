-- schema.sql: the whole RAPID schema, applied once to an empty
-- PostgreSQL 18 database:
--
--   psql -v ON_ERROR_STOP=1 -f database/schema.sql
--
-- Design authority: rapid_docs foundation.
-- Every published product row names the job that wrote it; the job names
-- its run. Published rows are never changed. `official` says, per product
-- and scientific key, which job's rows are official, and which run is live
-- per survey and dataset; one `<table>_official` view per product table
-- shows the official rows. Nothing here is ever deleted.
--
-- Scientific keys (every key is stored in `official.key` as a jsonb object
-- whose names are the column names below, e.g.
-- {"dataset": "d", "expid": 7, "sca": 3, "fid": 1}):
--
--   exposures                          dataset, expid
--   l2files, diffimages, sources,
--   packets                            dataset, expid, sca, fid
--   refimages                          dataset, field, fid
--   psfs                               dataset, fid, sca, kind (science)
--                                      dataset, psf_set, fid, sca, kind (reference)
--   catalogs                           dataset, name, version
--
-- An `expid` is the integer `exposure_ids` handed out for the producer's
-- own name for the exposure within its dataset (rapid_docs exposure-id); it
-- carries no meaning, and the name beside it says which exposure it is.
--
-- A set (a reference image, a source set, a packet set) is identified by its
-- job: its child rows (refimimages, refimcatalogs, refimmeta, sources,
-- objects, memberships, packets, forced) carry the set's job and
-- their own id, and their views join through the set's open binding on
-- (product, job).
-- No statement of the running pipeline makes a table. The tables that grow with
-- the sky observed (sources, xsources, xsource_scores, objects, memberships, xobjects,
-- xmemberships, forced) are each divided by sky into a fixed number of pieces,
-- made once, below: "The pieces of the divided tables".
-- A row is here only if the pipeline or a named query (queries.sql) searches
-- for it. The rest of what a job made and read is in its attempt's files,
-- which its row leads to: jobs.manifest names the attempt's prefix and each
-- output's file (rapidpipe.foundation.published).
-- The object catalog has no binding of its own: a difference job's founded
-- objects and memberships ride on its source set's binding.
--
-- No row carries a "best" flag or a version number: which rows are official is
-- a binding's to say, and which execution made a row is its job's.

--------------------------------------------------------------------------------
-- Static tables
--------------------------------------------------------------------------------

CREATE TABLE filters (
    fid smallint PRIMARY KEY,                        -- FITS-header keyword: FILTERID
    filter character varying(16) NOT NULL UNIQUE     -- FITS-header keyword: FILTER
);

INSERT INTO filters (fid, filter) VALUES
    (1, 'F184'), (2, 'H158'), (3, 'J129'), (4, 'K213'),
    (5, 'R062'), (6, 'Y106'), (7, 'Z087'), (8, 'W146');

CREATE TABLE scas (
    sca smallint PRIMARY KEY CHECK (sca BETWEEN 1 AND 18)
);

INSERT INTO scas (sca) SELECT generate_series(1, 18);

CREATE TABLE surveys (
    program_id integer PRIMARY KEY,                  -- Roman program number, negative for simulations
    program_title character varying(255) NOT NULL,
    category character varying(6),                   -- CCS, GAS, GI, CAL, COM, ENG, ..., SIM
    created timestamp without time zone DEFAULT now() NOT NULL
);

-- One negative id per simulation, the commissioning programs, and the calibration, core community (CCS) and general astrophysics (GAS) programs, titled from STScI's Roman program pages.
INSERT INTO surveys (program_id, program_title, category) VALUES
    (-1, 'SOCSIMS GBTDS', 'SIM'),
    (-2, 'OpenUniverse', 'SIM'),
    (-3, 'RimTimSims', 'SIM'),
    (-4, 'SOCSIMS HLWAS', 'SIM'),
    (-5, 'RAPID sims', 'SIM'),
    (1006, 'WFI photometric and astrometric performance', 'COM'),
    (1007, 'WFI Bandpass Uniformity', 'COM'),
    (1008, 'WFI Photometric Stability', 'COM'),
    (1018, 'Crowded Field Time Series', 'COM'),
    (1020, 'Backgrounds', 'COM'),
    (1043, 'Ice Characterization (Imaging)', 'COM'),
    (1049, 'RAPID Implementation', 'COM'),
    (1053, 'High-Extinction Guiding Opportunity Activity', 'COM'),
    (1054, 'Early GBTDS observations', 'COM'),
    (1055, 'Time Series of a Second Crowded Field', 'COM'),
    (1062, 'Early Demonstration of HLTDS observation strategy and performance', 'COM'),
    (1083, 'Ecliptic Plane Moving Object Study', 'COM'),
    (1064, 'WFI dark current calibration', 'CAL'),
    (1065, 'WFI photometric and astrometric performance', 'CAL'),
    (1066, 'WFI flat field and linearity calibration', 'CAL'),
    (1067, 'WFI Photometric Stability', 'CAL'),
    (1068, 'WFI Photometry Spatial Uniformity', 'CAL'),
    (1069, 'Flux Calibration', 'CAL'),
    (1070, 'CAL Bandpass Variation Characterization', 'CAL'),
    (1071, 'Roman WFI Sub-pixel Response Calibration', 'CAL'),
    (1072, 'Roman WFI Cross Calibration Program', 'CAL'),
    (1073, 'Ice Characterization (Imaging)', 'CAL'),
    (1074, 'Ice decontamination and rebaseline', 'CAL'),
    (1075, 'Count-rate dependent nonlinearity (Direct)', 'CAL'),
    (1076, 'Lamp-On/Lamp-Off (LOLO) Calibration', 'CAL'),
    (1077, 'Dispersion Solution - Grism', 'CAL'),
    (1078, 'Dispersion Solution - Prism', 'CAL'),
    (1079, 'Edge/Trace mapping, Spectral PSF, and Relative flux - Grism', 'CAL'),
    (1080, 'Edge/Trace mapping, Spectral PSF, and Relative flux - Prism', 'CAL'),
    (1081, 'Absolute flux and spectrophotometric stability - Grism', 'CAL'),
    (1082, 'Absolute flux and spectrophotometric stability - Prism', 'CAL'),
    (1400, 'Roman High-Latitude Wide-Area Survey', 'CCS'),
    (1410, 'Roman High Latitude Time Domain Survey', 'CCS'),
    (1420, 'Galactic Bulge Time Domain Survey', 'CCS'),
    (1430, 'Roman Galactic Plane Survey', 'GAS'),
    (2000, 'The First Complete Census of Stars in Key Globular Clusters', 'GAS'),
    (2001, 'Roman eXtreme Deep Field (RXDF): transformative science at Roman''s limit', 'GAS'),
    (2002, 'A Legacy Survey of Andromeda and Triangulum with Roman', 'GAS'),
    (2003, 'GRACE: The Grism Reionization And Cosmic Evolution Survey', 'GAS'),
    (2004, 'The Roman-Kepler Legacy Survey', 'GAS');

CREATE TABLE fields (
    field integer PRIMARY KEY,                       -- Roman tessellation index for (ra0,dec0)
    hp6 integer NOT NULL,
    hp9 integer NOT NULL,
    ra1 double precision NOT NULL,                   -- lower-left corner
    dec1 double precision NOT NULL,
    ra2 double precision NOT NULL,                   -- lower-right corner
    dec2 double precision NOT NULL,
    ra3 double precision NOT NULL,                   -- upper-right corner
    dec3 double precision NOT NULL,
    ra4 double precision NOT NULL,                   -- upper-left corner
    dec4 double precision NOT NULL,
    ra0 double precision NOT NULL,                   -- centre
    dec0 double precision NOT NULL
);

--------------------------------------------------------------------------------
-- Bookkeeping: datasets, runs, jobs, job_inputs, official
--------------------------------------------------------------------------------

-- A dataset is the set of inputs whose objects are shared (rapid_docs
-- datasets): registered once, by `rapidpipe dataset create`, before its first
-- run. runs.dataset references it, so `run create` refuses a name it does not
-- hold and a misspelt name cannot found an object catalog of its own. A run
-- records its own survey and overlay. injected is the one authority for what is
-- made from injected copies: every dataset of them carries their catalogue
-- version, a label's injected side and one made by hand alike.
CREATE TABLE datasets (
    name text PRIMARY KEY,                           -- the dataset every scientific key carries
    description text NOT NULL,
    created timestamp with time zone DEFAULT now() NOT NULL,
    injected text CHECK (injected <> '')             -- the synthetic catalogue's version its images were injected from; null: as delivered
);

-- Flight is one dataset for every program (rapid_docs datasets, Flight data).
INSERT INTO datasets (name, description) VALUES
    ('flight', 'Flight, every program; the first, program 1049');

-- A run is a recipe someone launched for a reason, for one survey and dataset.
CREATE TABLE runs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    who text NOT NULL,
    created timestamp with time zone DEFAULT now() NOT NULL,
    why text NOT NULL,
    revision text NOT NULL,                          -- code revision
    settings jsonb NOT NULL,                         -- the full settings body, resolved
    layers jsonb,                                    -- its hash and the layers it was resolved from (rapidpipe.foundation.layers); null when it was recorded without them
    survey text NOT NULL,
    dataset text NOT NULL REFERENCES datasets (name),
    stopped timestamp with time zone,              -- when `rapidpipe run stop` closed the run to further jobs; null while it takes them
    stopped_by text,                                 -- who stopped it
    stopped_why text,                                -- and why
    CHECK ((stopped IS NULL) = (stopped_by IS NULL) AND (stopped IS NULL) = (stopped_why IS NULL))
);

-- A job is one execution of one stage under a run.
CREATE TABLE jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run bigint NOT NULL REFERENCES runs (id),
    stage text NOT NULL,
    scope jsonb NOT NULL,
    state text DEFAULT 'launched' NOT NULL
        CHECK (state IN ('launched', 'running', 'published', 'failed')),
    image_digest text,                               -- none for a local checkout
    instance_type text,                              -- the EC2 instance type it ran on; null when unknown
    settings_hash text,
    published_attempt integer,
    manifest jsonb,
    refusal text,                                    -- why the automatic binding was refused, why Batch ended it unrecorded, or why the stage failed (a named failure's message, any other exception's type and message)
    launched timestamp with time zone DEFAULT now() NOT NULL,
    started timestamp with time zone,
    ended timestamp with time zone,
    exit_code integer,
    kafka_published_at timestamp with time zone,      -- every packet of its set acknowledged by the topic
    kafka_partition integer,                         -- the partition its set's acknowledgements named
    kafka_first_offset bigint,                       -- the first and last offsets they gave; other sets interleave between
    kafka_last_offset bigint,
    batch_job_id text,                               -- the Batch job of its latest submission; null for a local job
    attempts jsonb DEFAULT '{}'::jsonb NOT NULL,     -- one entry per Batch submission, keyed by Batch job id (rapidpipe.foundation.attempts)
    cells integer[] DEFAULT '{}' NOT NULL,           -- the sky cells of its rows in the divided tables, written by the publisher with them: where to read a job's rows
    CHECK ((state = 'published') = (published_attempt IS NOT NULL))
);

CREATE INDEX jobs_run_idx ON jobs (run);
CREATE INDEX jobs_state_idx ON jobs (state);

-- Official bindings: a product binding (product, key, job) or the live
-- binding (survey, dataset, run). Both directions of a change are
-- attributed on the row, so a change group's effect is the rows it opened
-- and the rows it closed.
CREATE SEQUENCE change_groups AS bigint;

CREATE TABLE official (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product text,
    key jsonb,
    job bigint REFERENCES jobs (id),
    run bigint REFERENCES runs (id),
    survey text,
    dataset text,
    opened_group bigint NOT NULL,
    opened_by text NOT NULL,
    opened_at timestamp with time zone DEFAULT now() NOT NULL,
    opened_why text NOT NULL,
    closed_group bigint,
    closed_by text,
    closed_at timestamp with time zone,
    closed_why text,
    CHECK (
        (job IS NOT NULL AND product IS NOT NULL AND key IS NOT NULL AND run IS NULL)
        OR (run IS NOT NULL AND survey IS NOT NULL AND dataset IS NOT NULL
            AND job IS NULL AND product IS NULL AND key IS NULL)),
    CHECK (
        (closed_at IS NULL AND closed_group IS NULL AND closed_by IS NULL AND closed_why IS NULL)
        OR (closed_at IS NOT NULL AND closed_group IS NOT NULL AND closed_by IS NOT NULL
            AND closed_why IS NOT NULL))
);

CREATE UNIQUE INDEX official_open_product_key ON official (product, key)
    WHERE closed_at IS NULL AND job IS NOT NULL;
CREATE UNIQUE INDEX official_open_live ON official (survey, dataset)
    WHERE closed_at IS NULL AND run IS NOT NULL;
CREATE INDEX official_open_product_job ON official (product, job)
    WHERE closed_at IS NULL;
CREATE INDEX official_opened_group_idx ON official (opened_group);
CREATE INDEX official_closed_group_idx ON official (closed_group);

-- A job's inputs, chosen at launch, or recorded at its read by the publisher
-- from the manifest's `reads`. Of those reads only the ones no other row gives
-- are kept (rapidpipe.foundation.publish.recorded_reads): a packet job's window
-- images (diffimages), the source sets it read that are not of one of those
-- images (sources), their science PSFs (psfs) and the packet sets whose forced
-- rows it reused (packets). The complete list is the `reads` of the attempt's
-- manifest.json, under the prefix the job's row names. The founding jobs of the
-- objects a difference matched are its memberships' and xmemberships' object_job.
--   input     a set the job reads (product, key, source_job)
--   expects   per output key, the open binding the job expects to replace
--             (binding), or none (binding null)
CREATE TABLE job_inputs (
    job bigint NOT NULL REFERENCES jobs (id),
    kind text NOT NULL CHECK (kind IN ('input', 'expects')),
    product text NOT NULL,
    key jsonb NOT NULL,
    source_job bigint REFERENCES jobs (id),
    binding bigint REFERENCES official (id)
);

-- A job's inputs, of one kind or of one kind and product: the packet stage's
-- reference and PSF lookups (JOB_REFERENCES_SQL, IMAGE_PSFS_SQL) over hundreds
-- of jobs reach only their product's rows, not every row those jobs own; a
-- lookup by job, or by job and kind, uses its leading columns.
CREATE INDEX job_inputs_job_product_idx ON job_inputs (job, kind, product);
CREATE INDEX job_inputs_source_job_idx ON job_inputs (source_job);

-- The exposure ids: the producer's own name for an exposure, unique within a
-- dataset, and the integer the database handed out for it (rapid_docs
-- exposure-id). Bookkeeping, as jobs and official are, not a product: no job
-- writes it and nothing binds it. The loop resolves the names of the stems it
-- is about to take in before it plans (rapidpipe.foundation.loop.exposure_ids:
-- INSERT ... ON CONFLICT DO NOTHING, then SELECT, committed before any intake
-- is submitted) and puts the id in each intake's scope; the intake checks its
-- scope's id against this table; `rapidpipe exposure id` resolves one by hand.
-- Rows are never changed or deleted, so a name keeps its id across passes,
-- reruns and runs of its dataset; one identity serves every dataset, so no two
-- exposures share an id the identity handed out, and the same exposure taken
-- into two datasets has two. The key is (dataset, expid), not expid alone: a
-- database brought forward by 2026-11-20-exposure-ids.sql holds ids that are
-- unique within a dataset and repeat across datasets, so every join to this
-- table matches on dataset too.
CREATE TABLE exposure_ids (
    expid integer GENERATED ALWAYS AS IDENTITY,
    dataset text NOT NULL,
    name text NOT NULL,                              -- the producer's name for the exposure (loop.stem_ids)
    created timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (dataset, expid),
    UNIQUE (dataset, name)
);

--------------------------------------------------------------------------------
-- Scientific tables: every row names its job
--------------------------------------------------------------------------------

CREATE TABLE exposures (
    job bigint NOT NULL REFERENCES jobs (id),
    dataset text NOT NULL,
    expid integer NOT NULL,                          -- exposure_ids' id for the producer's name of the exposure
    dateobs timestamp without time zone NOT NULL,    -- DATE-OBS
    exptime real NOT NULL,                           -- EXPTIME
    program_id integer,                              -- the file's PROGRAM, or the dataset's [intake] program_id
    -- The Roman observation identifiers, ASDF meta.observation: null for a
    -- source that has none.
    execution_plan smallint,                         -- EXECPLAN
    pass smallint,                                   -- PASS
    segment smallint,                                -- SEGMENT
    observation smallint,                            -- OBSERVTN
    visit smallint,                                  -- VISIT
    exposure smallint,                               -- EXPOSURE
    visit_id character varying(19),                 -- VISIT_ID
    observation_id character varying(28),           -- OBS_ID
    UNIQUE (dataset, expid, job)
);

-- An L2 file taken in: its WCS, its centre and corners, and its calibration.
CREATE TABLE l2files (
    rid integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    job bigint NOT NULL REFERENCES jobs (id),
    dataset text NOT NULL,
    expid integer NOT NULL,
    sca smallint NOT NULL REFERENCES scas (sca),     -- SCA-NUM
    fid smallint NOT NULL REFERENCES filters (fid),
    field integer NOT NULL,                          -- Roman tessellation index for (ra0,dec0)
    hp6 integer NOT NULL,
    hp9 integer NOT NULL,
    dateobs timestamp without time zone NOT NULL,    -- DATE-OBS
    mjdobs double precision NOT NULL,                -- MJD-OBS
    exptime real NOT NULL,                           -- EXPTIME
    infobits integer DEFAULT 0 NOT NULL,
    filename character varying(255) NOT NULL,
    checksum character varying(32) NOT NULL,         -- MD5 of the file
    status smallint DEFAULT 0 NOT NULL,
    crval1 double precision NOT NULL,
    crval2 double precision NOT NULL,
    crpix1 real NOT NULL,
    crpix2 real NOT NULL,
    cd11 double precision NOT NULL,
    cd12 double precision NOT NULL,
    cd21 double precision NOT NULL,
    cd22 double precision NOT NULL,
    ra double precision NOT NULL,                    -- RA_TARG
    dec double precision NOT NULL,                   -- DEC_TARG
    zptmag real,
    limmag real,                                     -- 5-sigma limiting magnitude, computed before publish
    overlapfields integer[] DEFAULT '{}'::integer[] NOT NULL,
    ra0 double precision NOT NULL,                   -- centre
    dec0 double precision NOT NULL,
    ra1 double precision NOT NULL,                   -- corners
    dec1 double precision NOT NULL,
    ra2 double precision NOT NULL,
    dec2 double precision NOT NULL,
    ra3 double precision NOT NULL,
    dec3 double precision NOT NULL,
    ra4 double precision NOT NULL,
    dec4 double precision NOT NULL,
    created timestamp without time zone DEFAULT now() NOT NULL,
    pixel_area_map text,                             -- PAMREF, the map's CRDS name; null when none
    mjdmid double precision,                         -- MJD-AVG, the exposure's mid-time; null: none recorded
    gain_eff real,                                   -- GAINEFF [e-/DN], effective gain from the L2 err; null: not derivable
    read_noise_eff real,                             -- RDNOIEFF [e-], effective readout noise from the L2 err; null: not derivable
    UNIQUE (dataset, expid, sca, fid, job)
);

CREATE INDEX l2files_job_idx ON l2files (job);
CREATE INDEX l2files_field_idx ON l2files (field);
CREATE INDEX l2files_mjdobs_idx ON l2files (mjdobs);
CREATE INDEX l2files_overlapfields_idx ON l2files USING gin (overlapfields);

-- A reference image, with the two of its quality numbers the queries select on.
CREATE TABLE refimages (
    rfid integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    job bigint NOT NULL REFERENCES jobs (id),
    dataset text NOT NULL,
    field integer NOT NULL,
    fid smallint NOT NULL REFERENCES filters (fid),
    filename character varying(255) NOT NULL,
    checksum character varying(32) NOT NULL,
    status smallint DEFAULT 0 NOT NULL,
    infobits integer DEFAULT 0 NOT NULL,
    nframes smallint,                                -- images in the stack
    cov5percent real,                                -- coverage-depth QA metric
    created timestamp without time zone DEFAULT now() NOT NULL,
    UNIQUE (dataset, field, fid, job)
);

CREATE INDEX refimages_job_idx ON refimages (job);

-- Reference membership: which L2 rows built a reference (child of refimages).
CREATE TABLE refimimages (
    job bigint NOT NULL REFERENCES jobs (id),        -- the reference's job
    rfid integer NOT NULL,                           -- the reference row
    rid integer NOT NULL,                            -- an L2 row it was built from
    UNIQUE (job, rfid, rid)
);

-- A reference's mosaic catalogs, keyed by reference and catalog type
-- (child of refimages).
CREATE TABLE refimcatalogs (
    rfcatid integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    job bigint NOT NULL REFERENCES jobs (id),        -- the reference's job
    rfid integer NOT NULL,
    cattype smallint NOT NULL,
    filename character varying(255) NOT NULL,
    checksum character varying(32) NOT NULL,
    UNIQUE (job, rfid, cattype)
);

-- A reference's quality measurements (child of refimages; rapid_docs
-- decision-refimmeta). hp6 and hp9 are of the reference's centre, mjdobsmin
-- and mjdobsmax of its coadded frames; npucatsources is null when no Photutils
-- catalog of the reference is made ([reference.psfcat] enabled).
CREATE TABLE refimmeta (
    rfid integer PRIMARY KEY REFERENCES refimages (rfid),
    job bigint NOT NULL REFERENCES jobs (id),        -- the reference's job
    field integer NOT NULL,                          -- Roman tessellation index for (ra0,dec0)
    hp6 integer NOT NULL,                            -- level-6 HEALPix index (NESTED) for (ra0,dec0)
    hp9 integer NOT NULL,                            -- level-9 HEALPix index (NESTED) for (ra0,dec0)
    fid smallint NOT NULL REFERENCES filters (fid),
    nframes smallint NOT NULL,                       -- images in the stack
    mjdobsmin double precision NOT NULL,             -- minimum MJD of the input images
    mjdobsmax double precision NOT NULL,             -- maximum MJD of the input images
    npixnan integer NOT NULL,                        -- NaN pixels in the reference image
    clmean real NOT NULL,                            -- pixel mean after clipping
    clstddev real NOT NULL,                          -- pixel standard deviation after clipping and reinflating
    clnoutliers integer NOT NULL,                    -- pixels discarded in clipping
    gmedian real NOT NULL,                           -- global pixel median
    datascale real NOT NULL,                         -- global robust spread, 0.5*(p84-p16)
    gmin real NOT NULL,                              -- global minimum pixel value
    gmax real NOT NULL,                              -- global maximum pixel value
    cov5percent real NOT NULL,                       -- coverage-depth QA metric (depth of at least 5)
    medncov real NOT NULL,                           -- median of the depth-of-coverage image
    medpixunc real NOT NULL,                         -- median of the uncertainty image
    fwhmmedpix real NOT NULL,                        -- FWHM_IMAGE of the SExtractor catalog's point sources [pixels]
    fwhmminpix real NOT NULL,                        -- minimum FWHM_IMAGE [pixels]
    fwhmmaxpix real NOT NULL,                        -- maximum FWHM_IMAGE [pixels]
    nsxcatsources integer NOT NULL,                  -- sources in the SExtractor catalog
    npucatsources integer                            -- sources in the Photutils catalog (null: none made)
);

CREATE INDEX refimmeta_job_idx ON refimmeta (job);
CREATE INDEX refimmeta_field_idx ON refimmeta (field);
CREATE INDEX refimmeta_hp6_idx ON refimmeta (hp6);
CREATE INDEX refimmeta_hp9_idx ON refimmeta (hp9);
CREATE INDEX refimmeta_fid_idx ON refimmeta (fid);
CREATE INDEX refimmeta_nframes_idx ON refimmeta (nframes);
CREATE INDEX refimmeta_cov5percent_idx ON refimmeta (cov5percent);

CREATE TABLE diffimages (
    pid integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    job bigint NOT NULL REFERENCES jobs (id),
    dataset text NOT NULL,
    expid integer NOT NULL,
    sca smallint NOT NULL REFERENCES scas (sca),
    fid smallint NOT NULL REFERENCES filters (fid),
    rid integer,                                     -- the L2 row it differenced (lineage, not a join key)
    rfid integer,                                    -- the reference row it used (lineage, not a join key)
    field integer NOT NULL,
    jd double precision,                             -- Julian date of start of image
    ra0 double precision NOT NULL,                   -- centre
    dec0 double precision NOT NULL,
    ra1 double precision NOT NULL,                   -- corners
    dec1 double precision NOT NULL,
    ra2 double precision NOT NULL,
    dec2 double precision NOT NULL,
    ra3 double precision NOT NULL,
    dec3 double precision NOT NULL,
    ra4 double precision NOT NULL,
    dec4 double precision NOT NULL,
    infobitssci integer NOT NULL,
    infobitsref integer NOT NULL,
    filename text NOT NULL,
    checksum character varying(32),
    status smallint DEFAULT 0 NOT NULL,
    created timestamp without time zone DEFAULT now() NOT NULL,
    UNIQUE (dataset, expid, sca, fid, job)
);

CREATE INDEX diffimages_job_idx ON diffimages (job);
CREATE INDEX diffimages_field_idx ON diffimages (field);
CREATE INDEX diffimages_jd_idx ON diffimages (jd);

-- A difference's quality measurements (child of diffimages; rapid_docs
-- decision-diffimmeta), with the quality gate's numbers beside them, null when
-- the job could not compute them. hp6 and hp9 are of the field's centre;
-- nsexcatsources counts both signs' SExtractor catalogs; dxrmsfin and dyrmsfin
-- are the gain match's measured RMS.
CREATE TABLE diffimmeta (
    pid integer PRIMARY KEY REFERENCES diffimages (pid),
    job bigint NOT NULL REFERENCES jobs (id),        -- the difference's job
    nsexcatsources integer NOT NULL,                 -- rows of both SFFT SExtractor catalogs, before the prefilter
    scalefacref real NOT NULL,                       -- gain-matching scale factor for the reference image
    dxrmsfin real NOT NULL,                          -- gain-matching x astrometric uncertainty (final), measured
    dyrmsfin real NOT NULL,                          -- gain-matching y astrometric uncertainty (final), measured
    dxmedianfin real NOT NULL,                       -- gain-matching dx astrometric median offset (final)
    dymedianfin real NOT NULL,                       -- gain-matching dy astrometric median offset (final)
    field integer NOT NULL,                          -- Roman tessellation index of the difference image
    hp6 integer NOT NULL,                            -- level-6 HEALPix index (NESTED) of the field's centre
    hp9 integer NOT NULL,                            -- level-9 HEALPix index (NESTED) of the field's centre
    fid smallint NOT NULL REFERENCES filters (fid),
    sca smallint NOT NULL REFERENCES scas (sca),
    n_xsources_read_positive integer,                -- positive SExtractor rows before the edge cut and prefilter
    n_xsources_prefiltered integer,                  -- positive xsources kept after the edge cut and prefilter
    n_xsources_snr_gt20 integer,                     -- kept positive xsources with PSF-fit S/N above 20
    usable_fraction real,                            -- difference pixels finite and covered, over all
    registration_px real,                            -- hypot(registration_dx_px, registration_dy_px) [pixels]
    core_fraction real,                              -- median residual within 2.5 px of a star over its flux
    ring_fraction real,                              -- median residual 2.5 to 6 px from a star over its flux
    sciimage_gmedian real,                           -- science image's global median, finite pixels [DN/s]
    sciimage_gdatascale real,                        -- science image's 0.5 * (p84 - p16), finite pixels [DN/s]
    sciimage_percentpixsat real,                     -- per cent of the science image's finite pixels saturated
    sciimage_fwhm real,                              -- science image's point-source FWHM [arcsec]
    refpsf_stars integer,                            -- stars the resampled reference's PSF is built from (or that passed its cuts)
    refpsf_sigma_px real,                            -- the built reference PSF stamp's second-moment sigma [pixels]
    ref_sigma_px real,                               -- median second-moment sigma of the chosen stars [pixels]
    sci_psf_sigma_px real,                           -- the science PSF stamp's second-moment sigma [pixels]
    ref_sci_sigma_ratio real,                        -- ref_sigma_px / sci_psf_sigma_px
    psf_centroid_offset_x_px real,                   -- reference PSF centroid minus science PSF centroid, x [pixels]
    psf_centroid_offset_y_px real,                   -- the same in y [pixels]
    psf_centroid_offset_radial_px real,              -- sqrt(x**2 + y**2) of the two offsets [pixels]
    sci_star_sigma_px real,                          -- median sigma of the science image's stars at the chosen stars [pixels]
    ref_sci_added_variance_px2 real                  -- ref_sigma_px**2 - sci_star_sigma_px**2 [pixels^2]
);

CREATE INDEX diffimmeta_job_idx ON diffimmeta (job);
CREATE INDEX diffimmeta_field_idx ON diffimmeta (field);
CREATE INDEX diffimmeta_hp6_idx ON diffimmeta (hp6);
CREATE INDEX diffimmeta_hp9_idx ON diffimmeta (hp9);
CREATE INDEX diffimmeta_fid_idx ON diffimmeta (fid);
CREATE INDEX diffimmeta_sca_idx ON diffimmeta (sca);

CREATE TABLE psfs (
    psfid integer GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    job bigint NOT NULL REFERENCES jobs (id),
    dataset text NOT NULL,
    fid smallint NOT NULL REFERENCES filters (fid),
    sca smallint NOT NULL REFERENCES scas (sca),
    kind text NOT NULL CHECK (kind IN ('science', 'reference')), -- a science image's PSF or a reference's
    psf_set text, -- the imported set a reference PSF belongs to; none for a science PSF
    filename character varying(255) NOT NULL,
    checksum character varying(32) NOT NULL,
    status smallint DEFAULT 0 NOT NULL,
    created timestamp without time zone DEFAULT now() NOT NULL,
    CHECK ((kind = 'reference') = (psf_set IS NOT NULL)),
    UNIQUE NULLS NOT DISTINCT (dataset, psf_set, fid, sca, kind, job)
);

CREATE INDEX psfs_job_idx ON psfs (job);

-- One source set per (dataset, expid, sca, fid) and job; a source is
-- (source set job, sid). The columns the alert provider's Source reads.
-- Divided by sky, as every table with a `cell` is ("The pieces of the divided
-- tables", below).
CREATE TABLE sources (
    job bigint NOT NULL,                             -- the source set's job
    sid bigint NOT NULL,                             -- the source's id within its set
    cell integer NOT NULL,                           -- the field's sky cell
    dataset text NOT NULL,
    expid integer NOT NULL,
    sca smallint NOT NULL,
    fid smallint NOT NULL,
    pid integer NOT NULL,                            -- the difference-image row it was found on
    id integer NOT NULL,                             -- photutils catalog id
    isdiffpos boolean DEFAULT true NOT NULL,
    field integer NOT NULL,
    hp6 integer NOT NULL,
    hp9 integer NOT NULL,
    mjdobs double precision NOT NULL,
    ra double precision NOT NULL,
    dec double precision NOT NULL,
    xfit real NOT NULL,
    yfit real NOT NULL,
    xerr real NOT NULL,
    yerr real NOT NULL,
    fluxfit real NOT NULL,
    fluxerr real NOT NULL,
    flags smallint NOT NULL,                         -- photutils' fit bits (to 1 << 11); RAPID's 1 << 14 = 16384 the bright
                                                     -- footprint, informational: eligible is flags & ~16384 = 0 (rapidpipe.products.diffimage)
    qfit real NOT NULL,
    cfit real NOT NULL,
    redchi real DEFAULT 0.0 NOT NULL,
    npixfit smallint NOT NULL,
    sharpness real NOT NULL,
    roundness1 real NOT NULL,
    roundness2 real NOT NULL,
    peak real NOT NULL,
    sumrat real,                                     -- pixel columns (rapidpipe.science.difference.columns),
    nneg smallint,                                   -- on a 5 x 5 stamp after a 64 px local background; null where
    nbad smallint,                                   -- unmeasurable (stamp off the image) or not computed
    rb real,                                         -- RuBR-AT score (rapidpipe.science.difference.realbogus), SFFT
    rblabel smallint,                                -- only; label 1 real, 0 bogus, -1 not scored; null: not computed
    UNIQUE (job, sid, cell)
) PARTITION BY HASH (cell);

-- A source set's SExtractor sources that can trigger an alert or be matched
-- to an object: of its xsources (rapidpipe.science.difference.xsources), the
-- rows whose SExtractor flags equal the run's [associate] xsource_flags, with
-- the columns the packet stage, the matching and the sky search read
-- (rapidpipe.science.difference.xsources.DATABASE_COLUMNS). Every row of the
-- set with every column is its job's xsources.parquet, numbered by the same
-- xsid. Written by the difference job beside its sources, a child of its
-- source set: an xsource is (source set job, xsid), and it is official when
-- its set is (xsources_official). Divided by the sky cell of its own field.
CREATE TABLE xsources (
    job bigint NOT NULL,                             -- the source set's job
    xsid bigint NOT NULL,                            -- the xsource's id within its set
    cell integer NOT NULL,                           -- the field's sky cell
    dataset text NOT NULL,
    expid integer NOT NULL,
    sca smallint NOT NULL,
    fid smallint NOT NULL,
    pid integer NOT NULL,                            -- the difference-image row it was found on
    isdiffpos boolean DEFAULT true NOT NULL,         -- t: the positive catalog, f: the negative
    ra double precision NOT NULL,                    -- ALPHAWIN_J2000
    dec double precision NOT NULL,                   -- DELTAWIN_J2000
    x real NOT NULL,                                 -- XWIN_IMAGE (one-based)
    y real NOT NULL,                                 -- YWIN_IMAGE (one-based)
    fluxap1 real NOT NULL,                           -- FLUX_APER_1, 3 px
    fluxerrap1 real NOT NULL,                        -- FLUXERR_APER_1
    awinimage real NOT NULL,                         -- AWIN_IMAGE
    bwinimage real NOT NULL,                         -- BWIN_IMAGE
    flags smallint NOT NULL,                         -- SExtractor's FLAGS
    field integer NOT NULL,
    hp6 integer NOT NULL,
    hp9 integer NOT NULL,
    mjdobs double precision NOT NULL,
    rb real,                                         -- RuBR-AT score; it and the columns to rblabel null: not computed
    sharpness real,
    roundness1 real,
    roundness2 real,
    fluxfit real,
    snrfit real,
    redchi real,
    npixfit smallint,
    flagsfit smallint,
    cfit real,
    rblabel smallint,
    errx2win real,                                   -- ERRX2WIN_IMAGE, pixel^2
    erry2win real,                                   -- ERRY2WIN_IMAGE
    errawinworld real,                               -- ERRAWIN_WORLD, deg
    errbwinworld real,                               -- ERRBWIN_WORLD, deg
    errthetawinworld real,                           -- ERRTHETAWIN_WORLD, deg from the RA axis
    x2win real,                                      -- X2WIN_IMAGE, pixel^2
    y2win real,                                      -- Y2WIN_IMAGE
    xywin real,                                      -- XYWIN_IMAGE
    UNIQUE (job, xsid, cell)
) PARTITION BY HASH (cell);

-- The scores of the scorers a run names beside RuBR-AT ([difference] scorers;
-- rapidpipe.science.difference.scorers): one row for each row of xsources they
-- scored, each scorer and version. RuBR-AT's score is xsources.rb and is not
-- here; a scorer's threshold is in its run's settings. Written by the
-- difference job with its xsources, whose (job, xsid, cell) a row names, and
-- official with them. Divided as xsources is.
CREATE TABLE xsource_scores (
    job bigint NOT NULL,                             -- the source set's job
    xsid bigint NOT NULL,                            -- the xsource's id within its set
    cell integer NOT NULL,                           -- the field's sky cell
    field integer NOT NULL,
    scorer text NOT NULL,                            -- its name, such as stand-in
    version text NOT NULL,                           -- the version of its weights
    score real NOT NULL,                             -- 0 to 1, 1 real
    UNIQUE (job, xsid, scorer, version, cell)
) PARTITION BY HASH (cell);

-- The object catalog, per dataset and field, append-only: an object is founded
-- by the difference job whose unmatched source it was; its id is the position
-- hash of that source. The publisher
-- reconciles a job's founded objects against those founded since its read
-- (rapidpipe.foundation.catalog), so no two jobs found one object. An object
-- names no survey: surveys overlap, and its members may come from more than
-- one; its run records the survey it was run for.
--
-- Each row of objects, memberships and forced is filed under its object's field
-- and that field's sky cell, so an object's row, memberships and forced
-- photometry are in the same numbered piece of their tables.
CREATE TABLE objects (
    job bigint NOT NULL,                             -- the difference job that founded it
    aid bigint NOT NULL,
    dataset text NOT NULL,
    field integer NOT NULL,
    cell integer NOT NULL,                           -- the object's field's sky cell
    ra0 double precision NOT NULL,                   -- founding position, the origin of its members' offsets
    dec0 double precision NOT NULL,
    UNIQUE (dataset, field, aid, job, cell)
) PARTITION BY HASH (cell);

CREATE INDEX objects_job_idx ON objects (job, aid);
CREATE INDEX objects_field_idx ON objects (dataset, field, job);

-- A difference job's memberships: each of its sources (source_job, sid) in
-- each object (object_job, aid) it matched, with the source's share of the
-- object's sufficient sums: its offsets from the object's founding position
-- (degrees, RA wrapped into [-180, 180)) and its fluxfit
-- (rapidpipe.science.statistics.sums). source_job is the job itself.
CREATE TABLE memberships (
    job bigint NOT NULL,                             -- the difference job
    object_job bigint NOT NULL,                      -- the object's founding job
    aid bigint NOT NULL,
    field integer NOT NULL,                          -- the object's field
    cell integer NOT NULL,                           -- the object's field's sky cell
    source_job bigint NOT NULL,                      -- the source set's job
    sid bigint NOT NULL,
    dra double precision NOT NULL,
    ddec double precision NOT NULL,
    flux double precision NOT NULL,
    UNIQUE (job, object_job, aid, source_job, sid, cell)
) PARTITION BY HASH (cell);

CREATE INDEX memberships_source_idx ON memberships (source_job, sid);
CREATE INDEX memberships_object_idx ON memberships (object_job, aid);

-- The xsources' object catalog: objects and memberships as above, of the
-- xsources of the SFFT difference image (both signs) instead of the sources. An
-- xobject is founded by the difference job whose unmatched xsource it was, with
-- that xsource's position, its aperture flux (flux0) and its field; the publisher
-- reconciles it as it does an object. Divided as objects is.
CREATE TABLE xobjects (
    job bigint NOT NULL,                             -- the difference job that founded it
    xaid bigint NOT NULL,
    dataset text NOT NULL,
    field integer NOT NULL,
    cell integer NOT NULL,                           -- the object's field's sky cell
    ra0 double precision NOT NULL,                   -- founding position, the origin of its members' offsets
    dec0 double precision NOT NULL,
    flux0 real NOT NULL,                             -- the founding xsource's fluxap
    UNIQUE (dataset, field, xaid, job, cell)
) PARTITION BY HASH (cell);

CREATE INDEX xobjects_job_idx ON xobjects (job, xaid);
CREATE INDEX xobjects_field_idx ON xobjects (dataset, field, job);

-- A difference job's xmemberships: each of its xsources
-- (source_job, xsid) in each xobject (object_job, xaid) it matched, with the
-- xsource's offsets from the xobject's founding position (degrees, RA wrapped
-- into [-180, 180)) and its fluxap, the xobject's sufficient sums.
CREATE TABLE xmemberships (
    job bigint NOT NULL,                             -- the difference job
    object_job bigint NOT NULL,                      -- the xobject's founding job
    xaid bigint NOT NULL,
    field integer NOT NULL,                          -- the xobject's field
    cell integer NOT NULL,                           -- the object's field's sky cell
    source_job bigint NOT NULL,                      -- the source set's job, whose xsources these are
    xsid bigint NOT NULL,
    dra double precision NOT NULL,
    ddec double precision NOT NULL,
    flux double precision NOT NULL,
    UNIQUE (job, object_job, xaid, source_job, xsid, cell)
) PARTITION BY HASH (cell);

CREATE INDEX xmemberships_source_idx ON xmemberships (source_job, xsid);
CREATE INDEX xmemberships_object_idx ON xmemberships (object_job, xaid);

-- A packet set: one row, its alerts' Avro file, the index of that file and
-- their count. The index file (packets.parquet) has one row per alert: its
-- trigger and object, and the offset and length of its record in the Avro
-- file. Which alerts carried an object is answered from the rows here by
-- set_alerts, below. A set of no alerts has its row, with npackets 0.
CREATE TABLE packets (
    job bigint PRIMARY KEY REFERENCES jobs (id),     -- the packet set's job
    dataset text NOT NULL,                           -- packet set key
    expid integer NOT NULL,
    sca smallint NOT NULL,
    fid smallint NOT NULL,
    source_job bigint NOT NULL REFERENCES jobs (id), -- the source set its triggers are of
    trigger_mjd double precision NOT NULL,           -- its alerts' midpointMjd: the mid-time of the trigger's exposure
    band character varying(16) NOT NULL,
    schema_version text NOT NULL,
    npackets integer NOT NULL,                       -- its alerts: the records of the Avro file, the rows of the index
    filename text NOT NULL,                          -- the Avro file
    index_filename text NOT NULL                     -- the index of it
);

CREATE INDEX packets_key_idx ON packets (dataset, expid, sca, fid);
CREATE INDEX packets_source_job_idx ON packets (source_job);

-- Forced photometry rows of a packet set.
CREATE TABLE forced (
    job bigint NOT NULL,                             -- the packet set's job
    forced_id bigint NOT NULL,                       -- hash of image, object and position
    aid bigint NOT NULL,
    field integer NOT NULL,                          -- the object's field
    cell integer NOT NULL,                           -- the object's field's sky cell
    rid integer NOT NULL,                            -- the L2 row measured
    pid integer NOT NULL,                            -- the difference-image row measured
    expid integer NOT NULL,
    sca smallint NOT NULL,
    fid smallint NOT NULL,
    band character varying(16) NOT NULL,
    mjdobs double precision NOT NULL,
    ra double precision NOT NULL,
    dec double precision NOT NULL,
    x real NOT NULL,
    y real NOT NULL,
    psf_flux double precision,
    psf_fluxerr double precision,
    science_flux double precision,
    science_fluxerr double precision,
    flags integer NOT NULL,
    time_proc double precision NOT NULL,
    mjdmid double precision,                         -- its image's l2files.mjdmid; null: none recorded
    UNIQUE (job, forced_id, cell)
) PARTITION BY HASH (cell);

-- The packet stage's reuse read probes each object's rows on its window's
-- images: aid is a position hash, so every run and dataset of the same sky
-- has rows of the object here, and pid keeps the probe off their heap pages.
CREATE INDEX forced_aid_pid_idx ON forced (aid, pid);

-- Reference catalogs as products: Gaia, NED, NED-LVS, solar-system predictions.
CREATE TABLE catalogs (
    job bigint NOT NULL REFERENCES jobs (id),
    dataset text NOT NULL,
    name text NOT NULL,
    version text NOT NULL,
    location text NOT NULL,
    UNIQUE (dataset, name, version, job)
);

-- The VPO's record of arrivals (rapidpipe.vpo.arrivals): one row per delivered
-- L2 version the catalogue lists, keyed by file set and the SOC's file date of
-- the row that started the delivery, with its kept copy and its mark, process
-- or hold, set by a named, dated rule of rapidpipe/settings/vpo-arrivals.toml.
-- Written by the duty arrivals alone; a pass updates only catalogue_rows,
-- kept_url and the mark's four columns of a recorded row.
CREATE TABLE arrivals (
    file_set text NOT NULL,                          -- the catalogue's fileSetName, a job scope's file
    delivered timestamp NOT NULL,                    -- the SOC's file date (UTC) of the row that started it
    catalogue_rows smallint NOT NULL,                -- catalogue rows that are this delivery
    program integer,
    filter text,
    detector smallint,
    exposure_type text,
    exposure_start timestamp,                        -- UTC
    first_seen timestamp with time zone NOT NULL,    -- RAPID's first sight; the first poll's time when baseline
    baseline boolean NOT NULL,                       -- seen in the catalogue's first poll: no receipt time known
    kept_url text,                                   -- the fetch duty's kept copy, or null
    mark text NOT NULL CHECK (mark IN ('process', 'hold')),
    rule text NOT NULL,                              -- the rule that set the mark
    rule_date date NOT NULL,                         -- that rule's own date
    marked_at timestamp with time zone NOT NULL,     -- when the mark was last set
    approved_for text[] DEFAULT '{}' NOT NULL,       -- version labels a person approved it for
    recorded_at timestamp with time zone DEFAULT now() NOT NULL,
    PRIMARY KEY (file_set, delivered)
);

CREATE INDEX arrivals_mark_idx ON arrivals (mark, rule);
CREATE INDEX arrivals_program_filter_idx ON arrivals (program, filter);
CREATE INDEX arrivals_exposure_start_idx ON arrivals (exposure_start);

-- Versions of the processing: a label, a person's name for one version, and
-- the one run that makes its products (the run pins revision and settings).
-- current_since set and retired_at null is the current marker; both null is
-- the candidate; at most one of each. The duty products makes the first
-- current label on an empty record (rapidpipe.vpo.products); people make the
-- rest. A label binds the image (image_digest, and job_definition, the Batch
-- revision every job of the label runs on), the settings (its run's body and
-- revision) and the calibration inputs its jobs read, named in its run's
-- settings when the label was made (calibration: the readable copy, the
-- pixel-area index, the PSF sets and the catalogue copies). topic
-- is the Kafka topic its run's packet sets are sent to, null for none: a
-- candidate and a first label have none, and a person names one when the
-- marker moves (rapidpipe vpo current LABEL --topic). store is the working
-- store its products are in, under <label>/, chosen when it is made; a label
-- with none gets no job. injected is the version of the synthetic catalogue
-- its arrivals get injected copies of (rapidpipe.vpo.injected_copies), null
-- for none, and injected_run its injected side: a second run, on a marked
-- dataset of its own, of the same image, settings and calibration inputs, which
-- reads those copies. topic is never that run's.
CREATE TABLE processing_versions (
    label text PRIMARY KEY,
    run bigint NOT NULL UNIQUE REFERENCES runs (id),
    made_at timestamp with time zone DEFAULT now() NOT NULL,
    made_by text NOT NULL,
    why text NOT NULL,
    current_since timestamp with time zone,
    retired_at timestamp with time zone,
    job_definition text,                             -- name:revision
    image_digest text,                               -- sha256:...
    calibration jsonb,
    topic text,                                      -- where its alerts go; null: nowhere
    store text CHECK (store IN ('flight-kept', 'flight-expiring', 'other-kept', 'other-expiring')),
    injected text,                                   -- the synthetic catalogue's version its arrivals are copied with; null: none
    injected_run bigint UNIQUE REFERENCES runs (id), -- the run of its injected side; null: it has none
    CHECK (injected_run IS NULL OR (injected IS NOT NULL AND injected_run <> run))
);

CREATE UNIQUE INDEX processing_versions_one_current ON processing_versions ((true))
    WHERE current_since IS NOT NULL AND retired_at IS NULL;
CREATE UNIQUE INDEX processing_versions_one_candidate ON processing_versions ((true))
    WHERE current_since IS NULL AND retired_at IS NULL;

-- What the duty products admitted at a label (rapidpipe.vpo.products): one row
-- per arrival and label, with when it was admitted and its image's state as
-- the duty's last pass found it (admitted, waiting on a reference, working,
-- finished, not searched, failed) with the reason, and when its products were
-- finished (its packet job's end). "not searched" is an end: under the
-- reference rule "doubling" the image has no reference of earlier passes to be
-- searched against. First sight is the arrival's first_seen, so the time from
-- first sight to finished products is a join. The injected_ columns say the
-- same of the arrival's image on the label's injected side, null where it was
-- not taken in there; but at a label whose run says [reference.generations]
-- injected_at_second_pass, injected_reason alone is set once the arrival is
-- owed an injected copy, and null says it has no injected side. Written by the duty alone. No
-- foreign key, as arrivals has none: the record is the VPO's, beside the runs,
-- and scripts/delete_dataset.py reads only tables a key joins to a run.
CREATE TABLE admissions (
    label text NOT NULL,                             -- a processing_versions label
    file_set text NOT NULL,
    delivered timestamp NOT NULL,
    admitted_at timestamp with time zone NOT NULL,
    state text NOT NULL CHECK (state IN ('admitted', 'waiting', 'working', 'finished', 'not searched', 'failed')),
    reason text,
    finished_at timestamp with time zone,
    changed_at timestamp with time zone NOT NULL,
    injected_admitted_at timestamp with time zone,   -- the same five of the arrival's image on the label's injected side; null: not taken there
    injected_state text CHECK (injected_state IN ('admitted', 'waiting', 'working', 'finished', 'not searched', 'failed')),
    injected_reason text,
    injected_finished_at timestamp with time zone,
    injected_changed_at timestamp with time zone,
    PRIMARY KEY (label, file_set, delivered),       -- (file_set, delivered) is an arrivals row's key
    CHECK ((injected_state IS NULL) = (injected_admitted_at IS NULL) AND (injected_state IS NULL) = (injected_changed_at IS NULL))
);

CREATE INDEX admissions_state_idx ON admissions (label, state);

-- What the catalogue duty has seen delivered (rapidpipe.vpo.catalogue): one row
-- per version of an exposure and detector that has L2, keyed as MAST's search
-- lists it, with the columns a fetch selection or an arrivals rule reads. A
-- pass inserts the versions it has not seen and changes no row. The whole
-- search row, and every row without L2, stays in the duties' store.
CREATE TABLE catalogue_l2 (
    file_set text NOT NULL,                          -- the search's fileSetName
    filedate timestamp NOT NULL,                     -- UTC, of whichever file of the set the row stands for
    product_level text NOT NULL,                     -- the levels the row lists, 2 among them
    first_seen timestamp,                            -- UTC, when the search first listed it; null: the baseline
    program integer,
    pass integer,
    optical_element text,
    detector text,
    exposure_type text,
    exposure_start_time timestamp,                   -- UTC
    calibration_software_version text,               -- the SOC's software that made this version
    crds_context text,                               -- and the CRDS context it used
    PRIMARY KEY (file_set, filedate, product_level)
);

-- The fetch duty's record (rapidpipe.vpo.fetch): one row per catalogue version
-- a selection took and a pass tried, kept, missing at source or failed, with
-- its kept copy's key and the source's identity. product_level is '' for
-- bytes no catalogue row ties to, kept under their own date. Written by the
-- duty fetch alone, a row as each version ends. No foreign key: RAPID's kept
-- copy is temporary, and this table goes with it.
CREATE TABLE fetches (
    file_set text NOT NULL,
    filedate timestamp NOT NULL,
    product_level text NOT NULL,
    selections text,                                 -- the selections that took it
    state text NOT NULL CHECK (state IN ('kept', 'missing', 'failed')),
    reason text,
    attempts integer,
    first_tried timestamp with time zone,
    last_tried timestamp with time zone,
    key text,                                        -- the kept copy, under the kept copies' root
    bytes bigint,
    sha256 text,
    confirmed boolean,
    source_bucket text,
    source_key text,
    source_bytes bigint,
    source_etag text,
    source_md5 text,
    source_stamp text,                               -- the source object's own stamp, as it gives it
    source_file_date text,                           -- the file's own meta.file_date, as read
    fetched_at timestamp with time zone,
    kept_at timestamp with time zone,
    download_s real,
    upload_s real,
    PRIMARY KEY (file_set, filedate, product_level)
);

-- The injected-copies duty's record (rapidpipe.vpo.injected_copies): one row per
-- arrival and version of the synthetic catalogue, from the first pass that
-- worked on it. state is waiting (the archive holds no source catalogue of it),
-- drawn (its sources are drawn and no render is submitted), rendering
-- (batch_job_id names the render), failed (reason) or made: copy_url and
-- truth_url name the copy and its truth, and the row never changes again.
-- outline is the sky the frame closed to every later draw, the four
-- [ra, dec] corners rapidpipe.science.injection.catalogue.outline gives, and
-- fields the sky tiles it reaches; both are written before the frame's
-- sources are, and never changed. sources counts those it drew, null until
-- their file is written. Written by the duty alone. No foreign key, as
-- arrivals has none.
CREATE TABLE injected_copies (
    version text NOT NULL,                           -- the catalogue's (processing_versions.injected)
    file_set text NOT NULL,
    delivered timestamp NOT NULL,                    -- (file_set, delivered) is an arrivals row's key
    state text NOT NULL CHECK (state IN ('waiting', 'drawn', 'rendering', 'failed', 'made')),
    reason text,                                     -- why it is waiting or failed
    changed_at timestamp with time zone NOT NULL,    -- when state was last written
    kept_url text,                                   -- the kept copy it was drawn on and is made from
    outline jsonb,
    fields integer[],
    sources integer,
    batch_job_id text,                               -- its latest render
    renders integer DEFAULT 0 NOT NULL,              -- how many were submitted
    copy_url text,
    truth_url text,
    made_at timestamp with time zone,                -- when the copy was written
    PRIMARY KEY (version, file_set, delivered),
    CHECK ((state = 'made') = (copy_url IS NOT NULL AND truth_url IS NOT NULL AND made_at IS NOT NULL)),
    CHECK ((outline IS NULL) = (fields IS NULL))
);

CREATE INDEX injected_copies_fields_idx ON injected_copies USING gin (fields);

-- The injected-score duty's record (rapidpipe.vpo.injected_score): one row per
-- pair, one arrival's image on the two sides of a label that has an injected
-- one, scored once each side has ended. The two changed_at are the admissions
-- row's when it was scored: where either differs now, a side was tried again
-- since, and the pair is scored again and its rows replaced. unpaired says why
-- the pair counts in no rate; twin_alerts are the real-bogus scores of the
-- delivered image's alerts, null for an alert without one, from which a cut is
-- worked out over whatever images are asked for. Written by the duty alone.
-- No foreign key, as admissions has none.
CREATE TABLE pair_scores (
    label text NOT NULL,                             -- (label, file_set) names one admissions row
    file_set text NOT NULL,
    scored_at timestamp with time zone NOT NULL,
    changed_at timestamp with time zone NOT NULL,
    injected_changed_at timestamp with time zone NOT NULL,
    unpaired text,                                   -- null: paired
    twin_alerts real[],                              -- null: its delivered side made none to read
    PRIMARY KEY (label, file_set)
);

-- One row per opportunity of a scored pair: a synthetic source on an image that
-- covers it (rapidpipe.science.injection.score, which defines the outcomes). A
-- pair's rows are written and replaced with its row above, in one transaction.
CREATE TABLE opportunity_scores (
    label text NOT NULL,
    file_set text NOT NULL,
    src_id bigint NOT NULL,                          -- the synthetic catalogue's
    kind text NOT NULL,
    placement text NOT NULL,
    control boolean NOT NULL,                        -- steady, or a change within the image's noise: nothing to find
    detected boolean NOT NULL,
    alerted boolean NOT NULL,                        -- an alert was made of it, held by the quality gate or not
    outcome text NOT NULL,
    change_njy double precision,                     -- expected, against the reference's frames; null: no reference covers it
    measured_njy double precision,                   -- null: not detected
    rb real,                                         -- the detection's real-bogus score
    PRIMARY KEY (label, file_set, src_id)
);

-- The record of alerts sent (rapidpipe.foundation.publish_kafka): one row per
-- image and topic, so an image's alerts go to a topic once, whichever version
-- of the processing makes them. The image is its L2 file set, the stem its
-- intake read (arrivals.file_set). dataset is '' for a packet set of a version
-- label's run, so every label shares one record of an image; a run with no
-- label is a test in a dataset of its own, and its images are that dataset's
-- alone. A sender inserts the row before it sends (the claim: claimed_at, and
-- sender, the packet job's own container, a sweep or a copy) and completes it
-- on the brokers' acknowledgements (sent_at, with the partition and the first
-- and last offsets they gave); a row with sent_at null is a send in flight or
-- one cut off, which a sweep finishes. Rows are never deleted. No foreign
-- key: what was sent stays sent when its dataset is deleted.
CREATE TABLE alert_sends (
    dataset text DEFAULT '' NOT NULL,                -- '' for a version label's set, else the set's dataset
    file_set text NOT NULL,
    topic text NOT NULL,
    job bigint NOT NULL,                             -- the packet set sent
    label text,                                      -- the set's version label, when its run has one
    sender text NOT NULL CHECK (sender IN ('job', 'sweep', 'copy')),
    claimed_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,                -- null: claimed, not known sent
    kafka_partition integer,
    kafka_first_offset bigint,
    kafka_last_offset bigint,
    PRIMARY KEY (dataset, file_set, topic)
);

-- The scope record (rapidpipe.vpo.scope): which delivered L2 this environment
-- fetches and processes, as named entries a person adds and ends by command
-- (rapidpipe vpo scope add, end, show), with no code release. An entry has one
-- set of conditions (program, filter, detector and exposure_type, each a list
-- of accepted values, and exposure_start_after, _before and _at_or_before,
-- UTC), read two ways: the fetch duty keeps every version the conditions of
-- any entry marking process match, and the arrivals duty marks by the first
-- entry in order (position, then added_at) whose conditions match, among the
-- shipped rules where an environment's own rules sit, under the entry's name
-- and rule_date; an entry that marks process does so only for a file set's
-- first version with a kept copy. An entry is in force from added_at until
-- ended_at, null while it is. It is never edited: a command ends it, writing
-- the three ended columns once, and another is added. Rows are never deleted,
-- so what was in force at any time is a query. One entry of a name is in
-- force at a time.
CREATE TABLE scope_entries (
    name text NOT NULL,                              -- the name its marks carry (arrivals.rule)
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    mark text NOT NULL CHECK (mark IN ('process', 'hold')),
    conditions jsonb NOT NULL,
    position double precision NOT NULL,              -- its place in the order the marks are decided, lowest first
    rule_date date NOT NULL,                         -- the date its marks carry (arrivals.rule_date)
    added_by text NOT NULL,
    added_why text NOT NULL,
    ended_at timestamp with time zone,               -- null: in force
    ended_by text,
    ended_why text,
    PRIMARY KEY (name, added_at),
    CHECK ((ended_at IS NULL) = (ended_by IS NULL) AND (ended_at IS NULL) = (ended_why IS NULL))
);

CREATE UNIQUE INDEX scope_entries_one_in_force ON scope_entries (name) WHERE ended_at IS NULL;

--------------------------------------------------------------------------------
-- The pieces of the divided tables: a fixed number each, made here only
--------------------------------------------------------------------------------

-- A row's sky cell is the level-8 HEALPix cell (NESTED, 13.7 arcminutes across,
-- about two detectors) that holds the centre of its field, so a field is in one
-- cell (rapidpipe.products.spatial.sky_cell); the publisher sets it from the
-- row's field. A table's rows are divided by hash of the cell. A read that names
-- its cells as values, `cell = ANY('{...}'::integer[])`, opens only their pieces,
-- which is how every stage reads; a detector's fields and their neighbours are in
-- a few cells. A query by hand that names no cell is still right: it looks in
-- every piece's index, a fixed cost. A job's rows are in the cells jobs.cells
-- names.
--
-- The number of pieces is the one value below. 64: a program of one small
-- region (the Kepler field's) is 12 cells, the largest holding 18 % of the
-- detections, and a wide survey is tens of thousands, so 64 spreads both; ten billion detections
-- at 300 bytes are then 47 GB a piece; and as a power of two it can be doubled
-- later one piece at a time, each splitting into two.
--
-- The divided tables declare no foreign key: the database would check one per
-- row loaded, under the publisher's locks, where the publisher sets `job` from
-- the job row it holds and takes the other jobs from rows already published.
DO $$
DECLARE
    pieces constant integer := 64;
    divided text;
BEGIN
    FOREACH divided IN ARRAY ARRAY['sources', 'xsources', 'xsource_scores', 'objects', 'memberships',
                                   'xobjects', 'xmemberships', 'forced'] LOOP
        FOR piece IN 0 .. pieces - 1 LOOP
            EXECUTE format('CREATE TABLE %I PARTITION OF %I FOR VALUES WITH (MODULUS %s, REMAINDER %s)',
                           divided || '_' || to_char(piece, 'FM000'), divided, pieces, piece);
        END LOOP;
    END LOOP;
END
$$;

-- The alerts of the packet sets `sets`, one row each: its trigger (source_job,
-- sid) and the object it carries. The packet stage's own choice, from the rows
-- it chose from: a set's triggers are its source set's xmembers, each carrying
-- the lowest of its xobjects, and where [packet] max_alerts cut them, the set's
-- npackets of highest |S/N| (rapidpipe.stages.packet.cap_triggers: the fit's
-- S/N, the 3 px aperture's where there is no fit; the arithmetic is on the
-- values as a client reads them, the shortest decimal of each real). The set's
-- index file says the same, and validate_run.py compares the two.
CREATE FUNCTION set_alerts(sets bigint[])
RETURNS TABLE (job bigint, source_job bigint, sid bigint, object_job bigint, aid bigint)
LANGUAGE sql STABLE AS $$
    WITH p AS MATERIALIZED (
        SELECT p.job, p.source_job, p.npackets FROM packets p WHERE p.job = ANY(sets)),
    triggers AS (
        SELECT DISTINCT ON (m.source_job, m.xsid) m.source_job, m.xsid, m.object_job, m.xaid
        FROM xmemberships m WHERE m.job = ANY(ARRAY(SELECT DISTINCT p.source_job FROM p))
        ORDER BY m.source_job, m.xsid, m.xaid, m.object_job),
    strengths AS (
        SELECT s.job, s.xsid,
               CASE WHEN s.fluxfit <> 0 AND s.snrfit <> 0
                         AND s.fluxfit NOT IN ('NaN', 'Infinity', '-Infinity')
                         AND s.snrfit NOT IN ('NaN', 'Infinity', '-Infinity')
                    THEN abs(s.fluxfit::text::float8
                             / (s.fluxfit::text::float8 / s.snrfit::text::float8))
                    WHEN s.fluxerrap1 <> 0
                         AND s.fluxap1 NOT IN ('NaN', 'Infinity', '-Infinity')
                         AND s.fluxerrap1 NOT IN ('NaN', 'Infinity', '-Infinity')
                    THEN abs(s.fluxap1::text::float8 / s.fluxerrap1::text::float8) END AS snr
        FROM xsources s WHERE s.job = ANY(ARRAY(SELECT DISTINCT p.source_job FROM p))),
    ranked AS (
        SELECT t.*, row_number() OVER (PARTITION BY t.source_job
                                       ORDER BY s.snr DESC NULLS LAST, t.xsid) AS place
        FROM triggers t JOIN strengths s ON s.job = t.source_job AND s.xsid = t.xsid)
    SELECT p.job, r.source_job, r.xsid, r.object_job, r.xaid
    FROM p JOIN ranked r ON r.source_job = p.source_job
    WHERE r.place <= p.npackets
$$;

--------------------------------------------------------------------------------
-- Official views: plain joins of rows to open bindings, every column plus
-- the binding id and the run.
--------------------------------------------------------------------------------

CREATE VIEW exposures_official AS
SELECT t.*, o.id AS binding, j.run
FROM exposures t
JOIN official o ON o.closed_at IS NULL AND o.product = 'exposures' AND o.job = t.job
    AND o.key = jsonb_build_object('dataset', t.dataset, 'expid', t.expid)
JOIN jobs j ON j.id = t.job;

CREATE VIEW l2files_official AS
SELECT t.*, o.id AS binding, j.run
FROM l2files t
JOIN official o ON o.closed_at IS NULL AND o.product = 'l2files' AND o.job = t.job
    AND o.key = jsonb_build_object('dataset', t.dataset, 'expid', t.expid, 'sca', t.sca, 'fid', t.fid)
JOIN jobs j ON j.id = t.job;

CREATE VIEW refimages_official AS
SELECT t.*, o.id AS binding, j.run
FROM refimages t
JOIN official o ON o.closed_at IS NULL AND o.product = 'refimages' AND o.job = t.job
    AND o.key = jsonb_build_object('dataset', t.dataset, 'field', t.field, 'fid', t.fid)
JOIN jobs j ON j.id = t.job;

CREATE VIEW refimimages_official AS
SELECT t.*, o.id AS binding, j.run
FROM refimimages t
JOIN official o ON o.closed_at IS NULL AND o.product = 'refimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

CREATE VIEW refimcatalogs_official AS
SELECT t.*, o.id AS binding, j.run
FROM refimcatalogs t
JOIN official o ON o.closed_at IS NULL AND o.product = 'refimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

CREATE VIEW refimmeta_official AS
SELECT t.*, o.id AS binding, j.run
FROM refimmeta t
JOIN official o ON o.closed_at IS NULL AND o.product = 'refimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

CREATE VIEW diffimages_official AS
SELECT t.*, o.id AS binding, j.run
FROM diffimages t
JOIN official o ON o.closed_at IS NULL AND o.product = 'diffimages' AND o.job = t.job
    AND o.key = jsonb_build_object('dataset', t.dataset, 'expid', t.expid, 'sca', t.sca, 'fid', t.fid)
JOIN jobs j ON j.id = t.job;

CREATE VIEW diffimmeta_official AS
SELECT t.*, o.id AS binding, j.run
FROM diffimmeta t
JOIN official o ON o.closed_at IS NULL AND o.product = 'diffimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

CREATE VIEW psfs_official AS
SELECT t.*, o.id AS binding, j.run
FROM psfs t
JOIN official o ON o.closed_at IS NULL AND o.product = 'psfs' AND o.job = t.job
    AND o.key = jsonb_strip_nulls(jsonb_build_object('dataset', t.dataset, 'psf_set', t.psf_set,
                                                     'fid', t.fid, 'sca', t.sca, 'kind', t.kind))
JOIN jobs j ON j.id = t.job;

CREATE VIEW sources_official AS
SELECT t.*, o.id AS binding, j.run
FROM sources t
JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

-- An official xsource: its source set is official.
CREATE VIEW xsources_official AS
SELECT t.*, o.id AS binding, j.run
FROM xsources t
JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

-- An official membership: its source set is official. A superseded source
-- set's memberships leave with it.
CREATE VIEW memberships_official AS
SELECT t.*, o.id AS binding, j.run
FROM memberships t
JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

-- An object with at least one official membership, its statistics the sum
-- of its official memberships' sufficient sums (rapidpipe.science.statistics.sums
-- turns them into means and spreads). An object whose memberships are all
-- superseded is absent here and stays in the catalog its run's difference
-- jobs read, so its id survives a re-difference.
CREATE VIEW objects_official AS
SELECT t.*, j.run, s.nsources, s.sumra, s.sumra2, s.sumdec, s.sumdec2, s.sumflux, s.sumflux2
FROM objects t
JOIN jobs j ON j.id = t.job
CROSS JOIN LATERAL (
    SELECT count(*)::integer AS nsources,
           sum(m.dra) AS sumra, sum(m.dra * m.dra) AS sumra2,
           sum(m.ddec) AS sumdec, sum(m.ddec * m.ddec) AS sumdec2,
           sum(m.flux) AS sumflux, sum(m.flux * m.flux) AS sumflux2
    FROM memberships m
    JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = m.job
    WHERE m.cell = t.cell AND m.object_job = t.job AND m.aid = t.aid
) s
WHERE s.nsources > 0;

-- An official xmembership: its source set is official (the xsources'
-- binding is the set's). A superseded source set's xmemberships leave with it.
CREATE VIEW xmemberships_official AS
SELECT t.*, o.id AS binding, j.run
FROM xmemberships t
JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

-- An xobject with at least one official xmembership, its statistics the sums
-- of its official xmemberships' sufficient sums.
CREATE VIEW xobjects_official AS
SELECT t.*, j.run, s.nsources, s.sumra, s.sumra2, s.sumdec, s.sumdec2, s.sumflux, s.sumflux2
FROM xobjects t
JOIN jobs j ON j.id = t.job
CROSS JOIN LATERAL (
    SELECT count(*)::integer AS nsources,
           sum(m.dra) AS sumra, sum(m.dra * m.dra) AS sumra2,
           sum(m.ddec) AS sumdec, sum(m.ddec * m.ddec) AS sumdec2,
           sum(m.flux) AS sumflux, sum(m.flux * m.flux) AS sumflux2
    FROM xmemberships m
    JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = m.job
    WHERE m.cell = t.cell AND m.object_job = t.job AND m.xaid = t.xaid
) s
WHERE s.nsources > 0;

CREATE VIEW packets_official AS
SELECT t.*, o.id AS binding, j.run
FROM packets t
JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

CREATE VIEW forced_official AS
SELECT t.*, o.id AS binding, j.run
FROM forced t
JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

CREATE VIEW catalogs_official AS
SELECT t.*, o.id AS binding, j.run
FROM catalogs t
JOIN official o ON o.closed_at IS NULL AND o.product = 'catalogs' AND o.job = t.job
    AND o.key = jsonb_build_object('dataset', t.dataset, 'name', t.name, 'version', t.version)
JOIN jobs j ON j.id = t.job;

-- The jobs' quality numbers, one row per job and metric.
CREATE VIEW job_metrics AS
SELECT j.run, j.id AS job, j.stage, r.dataset, r.survey, j.state, j.scope,
       (j.scope ->> 'expid')::integer AS expid,
       (j.scope ->> 'sca')::smallint AS sca,
       (j.scope ->> 'fid')::smallint AS fid,
       (j.scope ->> 'field')::integer AS field,
       j.scope ->> 'file' AS file,
       m.metric,
       m.value
FROM jobs j
JOIN runs r ON r.id = j.run
CROSS JOIN LATERAL (
    SELECT e.key AS metric, (e.value #>> '{}')::double precision AS value
    FROM jsonb_each(j.manifest -> 'metrics') e
    WHERE jsonb_typeof(e.value) = 'number'
    UNION ALL
    SELECT 'container_seconds', extract(epoch FROM j.ended - j.started)::double precision
    WHERE j.state = 'published' AND j.started IS NOT NULL AND j.ended IS NOT NULL
    UNION ALL
    SELECT s.metric, s.value
    FROM (SELECT count(*) AS n,
                 count(*) FILTER (WHERE a.value ->> 'status_reason' LIKE 'Host EC2%') AS reclaims,
                 count(*) FILTER (WHERE a.value ? 'hedged') AS hedges,
                 coalesce(sum(extract(epoch FROM
                     coalesce(a.value ->> 'ended', a.value ->> 'stopped', a.value ->> 'hedged')::timestamptz
                     - (a.value ->> 'started')::timestamptz))
                     FILTER (WHERE a.value ? 'started'
                             AND coalesce(a.value ->> 'outcome', '') <> 'published'
                             AND coalesce(a.value ->> 'ended', a.value ->> 'stopped', a.value ->> 'hedged') IS NOT NULL),
                     0) AS lost
          FROM jsonb_each(j.attempts) a) t
    CROSS JOIN LATERAL (VALUES ('batch_submissions', t.n::double precision),
                               ('reclaims', t.reclaims::double precision),
                               ('hedges', t.hedges::double precision),
                               ('lost_seconds', t.lost::double precision)) s (metric, value)
    WHERE t.n > 0
) m;

COMMENT ON VIEW job_metrics IS
    'One row per job and metric: its manifest''s metrics (the stage that computed it, its units and denominator are in that stage''s module docstring: intake: masked_fraction; reference: rapidpipe.science.reference.measure.quality_metrics; difference: rapidpipe.stages.difference and rapidpipe.science.difference.metrics; packet: rapidpipe.stages.packet), container_seconds (a published job''s started to ended, its publishing attempt), and from jobs.attempts batch_submissions, reclaims (status reason Host EC2), hedges and lost_seconds (started to end of every submission not published). A metric a job could not compute is absent, never zero. The scope columns are null where the stage''s scope lacks the key.';

--------------------------------------------------------------------------------
-- Q3C: the extension and its indexes on image centres and object positions.
-- A developer's container may lack q3c; then this block says so and the
-- schema is complete without them.
--------------------------------------------------------------------------------

DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS q3c;
    CREATE INDEX l2files_radec_idx ON l2files (q3c_ang2ipix(ra0, dec0));
    CREATE INDEX diffimages_radec_idx ON diffimages (q3c_ang2ipix(ra0, dec0));
    CREATE INDEX objects_radec_idx ON objects (q3c_ang2ipix(ra0, dec0));
    CREATE INDEX xobjects_radec_idx ON xobjects (q3c_ang2ipix(ra0, dec0));
    CREATE INDEX fields_radec_idx ON fields (q3c_ang2ipix(ra0, dec0));
EXCEPTION WHEN feature_not_supported OR undefined_file THEN
    RAISE NOTICE 'q3c is not available (%); the q3c indexes are not created', SQLERRM;
END
$$;
