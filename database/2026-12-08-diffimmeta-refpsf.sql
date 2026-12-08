-- The resampled reference's PSF on diffimmeta (rapid_docs
-- decision-infobitssci-refpsf-bits): ten nullable columns, the
-- measurement's numbers that infobitssci bits 18 to 21 are set from, which
-- the difference stage writes under every reference_psf mode.
-- diffimmeta_official is recreated so its columns are the table's.
-- schema.sql carries them for a fresh database; this file brings an existing
-- one to it, applied once, after 2026-12-07-xsources-xfit.sql, in one
-- transaction, as postgres. The view reaches the pipeline's roles through the
-- schema's default privileges, as the 2026-12-06 file's did. No row is
-- backfilled: differences published before it read null in the new columns.
-- A second application fails at the ALTER (the column exists) and changes
-- nothing.

BEGIN;

ALTER TABLE diffimmeta
    ADD COLUMN refpsf_stars integer,
    ADD COLUMN refpsf_sigma_px real,
    ADD COLUMN ref_sigma_px real,
    ADD COLUMN sci_psf_sigma_px real,
    ADD COLUMN ref_sci_sigma_ratio real,
    ADD COLUMN psf_centroid_offset_x_px real,
    ADD COLUMN psf_centroid_offset_y_px real,
    ADD COLUMN psf_centroid_offset_radial_px real,
    ADD COLUMN sci_star_sigma_px real,
    ADD COLUMN ref_sci_added_variance_px2 real;

DROP VIEW diffimmeta_official;
CREATE VIEW diffimmeta_official AS
SELECT t.*, o.id AS binding, j.run
FROM diffimmeta t
JOIN official o ON o.closed_at IS NULL AND o.product = 'diffimages' AND o.job = t.job
JOIN jobs j ON j.id = t.job;

COMMIT;
