-- What the SOC made each delivered version with (rapidpipe.vpo.catalogue;
-- rehearsal-build task 3): the columns calibration_software_version and
-- crds_context of catalogue_l2, as MAST's search gives them, so the record
-- tells a reprocessing's versions apart and a fetch selection or an arrivals
-- rule can name them. schema.sql carries them for a fresh database; this file
-- brings an existing one to it, applied once, in one transaction, as postgres,
-- in the database that holds catalogue_l2, after
-- 2026-12-24-catalogue-l2-fetches.sql. It only adds: rows already there keep
-- nulls, since a pass changes no row, and it is safe under the image that runs
-- before it, which names its columns. The image that writes the two needs it.

BEGIN;

ALTER TABLE catalogue_l2
    ADD COLUMN calibration_software_version text,    -- the SOC's software that made this version
    ADD COLUMN crds_context text;                    -- and the CRDS context it used

COMMIT;
