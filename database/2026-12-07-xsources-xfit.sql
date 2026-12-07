-- The PSF fit's centroid on xsources, and SExtractor's AWIN_WORLD and
-- BWIN_WORLD off it (rapid_docs decision-xsources-xfit): two nullable
-- columns, xfit and yfit, the zero-based position the difference stage's
-- PSF fit finds at each prefiltered xsource, which it writes; and the
-- columns awinworld and bwinworld dropped. Each child xsources_<yyyymmdd>_<sca>
-- was made LIKE the parent and then inherited it, so its columns are its
-- own as well as inherited: the parent's ADD COLUMN reaches every child, but
-- its DROP COLUMN leaves them, so each child drops them here too, keeping
-- every child's columns the parent's, in its order, as xsources_of reads
-- them. xsources_official, which names the dropped columns through t.*, is
-- dropped first and recreated after, so its columns are the table's; it
-- reaches the pipeline's roles through the schema's default privileges, as
-- the 2026-12-06 file's view did. Existing rows read null in xfit and yfit
-- (no backfill), and lose their awinworld and bwinworld. schema.sql carries
-- the change for a fresh database; this file brings an existing one to it,
-- applied once, after 2026-12-06-diffimmeta-infobitssci.sql, in one
-- transaction, as postgres, with no difference or import job running. A
-- second application fails at the first ALTER (the column is gone) and
-- changes nothing.

BEGIN;

DROP VIEW xsources_official;

ALTER TABLE xsources
    DROP COLUMN awinworld,
    DROP COLUMN bwinworld,
    ADD COLUMN xfit real,                            -- the PSF fit's x_fit (zero-based); null: not fitted
    ADD COLUMN yfit real;                            -- the PSF fit's y_fit (zero-based)

DO $$
DECLARE
    child regclass;
BEGIN
    FOR child IN SELECT inhrelid::regclass FROM pg_inherits
                 WHERE inhparent = 'public.xsources'::regclass LOOP
        EXECUTE format('ALTER TABLE %s DROP COLUMN awinworld, DROP COLUMN bwinworld', child);
    END LOOP;
END
$$;

CREATE VIEW xsources_official AS
SELECT t.*, o.id AS binding, j.run
FROM xsources t
JOIN official o ON o.closed_at IS NULL AND o.product = 'sources' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

COMMIT;
