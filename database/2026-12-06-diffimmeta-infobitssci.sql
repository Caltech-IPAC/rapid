-- The difference's grade in diffimages.infobitssci (rapid_docs
-- decision-infobitssci-gate): diffimmeta's registration_offset renamed
-- registration_px, and four nullable columns, the science image's numbers
-- that bits 6 to 9 are set from, which the difference stage writes.
-- diffimmeta_official is recreated so its columns are the table's.
-- schema.sql carries them for a fresh database; this file brings an existing
-- one to it, applied once, after 2026-12-04-diffimmeta.sql, in one
-- transaction, as postgres. The view reaches the pipeline's roles through the
-- schema's default privileges, as the 2026-12-04 file's did. No row is
-- backfilled: differences published before it read null in the new columns.

BEGIN;

ALTER TABLE diffimmeta RENAME COLUMN registration_offset TO registration_px;
ALTER TABLE diffimmeta
    ADD COLUMN sciimage_gmedian real,                -- science image's global median, finite pixels [DN/s]
    ADD COLUMN sciimage_gdatascale real,             -- science image's 0.5 * (p84 - p16), finite pixels [DN/s]
    ADD COLUMN sciimage_percentpixsat real,          -- per cent of the science image's finite pixels saturated
    ADD COLUMN sciimage_fwhm real;                   -- science image's point-source FWHM [arcsec]

DROP VIEW diffimmeta_official;
CREATE VIEW diffimmeta_official AS
SELECT t.*, o.id AS binding, j.run
FROM diffimmeta t
JOIN official o ON o.closed_at IS NULL AND o.product = 'diffimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

COMMIT;
