-- dev's DiffImMeta, a difference's quality measurements with the quality
-- gate's numbers beside them, written by each difference job (rapid_docs
-- decision-diffimmeta): the diffimmeta table, its indexes and
-- diffimmeta_official. schema.sql carries them for a fresh database; this
-- file brings an existing one to it, applied once, in one transaction, as
-- postgres. It only adds a table and a view, which reach the pipeline's roles
-- through the schema's default privileges (docs/foundation-smdc-step.md,
-- part 3 of the SMDC step). No row is backfilled: differences published
-- before it have none.

BEGIN;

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
    registration_offset real,                        -- hypot(registration_dx_px, registration_dy_px) [pixels]
    core_fraction real,                              -- median residual within 2.5 px of a star over its flux
    ring_fraction real                               -- median residual 2.5 to 6 px from a star over its flux
);

CREATE INDEX diffimmeta_job_idx ON diffimmeta (job);
CREATE INDEX diffimmeta_field_idx ON diffimmeta (field);
CREATE INDEX diffimmeta_hp6_idx ON diffimmeta (hp6);
CREATE INDEX diffimmeta_hp9_idx ON diffimmeta (hp9);
CREATE INDEX diffimmeta_fid_idx ON diffimmeta (fid);
CREATE INDEX diffimmeta_sca_idx ON diffimmeta (sca);

CREATE VIEW diffimmeta_official AS
SELECT t.*, o.id AS binding, j.run
FROM diffimmeta t
JOIN official o ON o.closed_at IS NULL AND o.product = 'diffimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

COMMIT;
