-- SExtractor's position uncertainties and second moments on xsources, and
-- the exposure's mid-time on l2files and forced (none in dev): the
-- windowed position's variances and covariance in pixel^2 and its error
-- ellipse on the sky, which the difference stage stores and the packet
-- stage converts to xErr, yErr, raErr and decErr; and its windowed
-- second moments in pixel^2, the packet's ixx, iyy and ixy. Nullable
-- with no default, so no table is rewritten; existing rows stay null (no
-- backfill), and these fields of theirs in a packet are null. The columns
-- are added to xsources and, by inheritance, to every child table
-- xsources_<yyyymmdd>_<sca>; a child made afterwards copies them. Also
-- the exposure's mid-time, mjdmid, on l2files, which intake writes, and on
-- forced and every child forced_<field>, which the packet stage copies
-- from the image's row. Existing l2files rows are filled here with the
-- start plus half the exposure time, what midpointMjd has been (a small
-- table); existing forced rows are not (77 million rows, 16 GB of the
-- database's 26 on 2026-11-30) and stay null, which the packet stage
-- reads as that same sum. The
-- xsources_official view on an existing database keeps the columns it was
-- made with and does not show these; the pipeline reads them through
-- xsources_of, whose row type is the table's. schema.sql carries the
-- columns for a fresh database; this file brings an existing one to it,
-- applied once, in one transaction, as postgres, with no difference or
-- packet job running. A second application fails at the statement (the
-- column exists) and changes nothing.

BEGIN;

ALTER TABLE xsources
    ADD COLUMN errx2win real,
    ADD COLUMN erry2win real,
    ADD COLUMN errxywin real,
    ADD COLUMN errawinworld real,
    ADD COLUMN errbwinworld real,
    ADD COLUMN errthetawinworld real,
    ADD COLUMN x2win real,
    ADD COLUMN y2win real,
    ADD COLUMN xywin real;

ALTER TABLE l2files ADD COLUMN mjdmid double precision;
UPDATE l2files SET mjdmid = mjdobs + exptime::double precision / 2 / 86400;

ALTER TABLE forced ADD COLUMN mjdmid double precision;

COMMIT;
