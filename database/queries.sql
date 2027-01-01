-- queries.sql: the read queries the official views must answer: ten on
-- histories, lineage and bindings, then the team's twelve spatial and status
-- shapes.
--
-- One statement per block. Each block opens with
--   -- name: <name>          a stable handle (tests/db/test_queries.py runs each)
--   -- returns: <columns>    the result's column names, in order
-- then comment lines saying what it answers.
-- Parameters are psycopg2 named placeholders, %(name)s; in psql, substitute
-- them by hand.
--
-- Rules the statements keep:
-- - Scientific keys, never row ids, join two products: an image key is
--   (dataset, expid, sca, fid), a reference's (dataset, field, fid). A
--   difference image's rid and rfid are lineage, not join keys.
-- - A failed execution publishes nothing, so `status` is a filter each
--   query states where it wants usable rows only (status > 0), never a view's.
-- - A query "within a named set" reads the base tables through that set's
--   recorded inputs, which are the authority, not the official views.
-- - sources, xsources, objects, memberships, xobjects, xmemberships and forced
--   are each divided by sky into a fixed number of pieces (schema.sql). A query
--   that names no sky cell is right and looks in every piece's index; one for
--   which speed matters names its cells as values, as the stages do.
-- - packets holds one row a set. Which alerts a set holds, and which object each
--   carries, is set_alerts(sets) (schema.sql); where an alert's record is in the
--   Avro file is in the set's index file, packets.index_filename.

--------------------------------------------------------------------------------
-- Histories, lineage and bindings: ten queries
--------------------------------------------------------------------------------

-- name: current_image_and_source_set
-- returns: rid, l2file, pid, diffimage, source_set, nsources
-- The current L2 file, difference image and source set for a dataset,
-- exposure, SCA and filter.
SELECT l.rid, l.filename AS l2file, d.pid, d.filename AS diffimage, o.job AS source_set,
       (SELECT count(*) FROM sources s WHERE s.job = o.job) AS nsources
FROM l2files_official l
LEFT JOIN diffimages_official d
    ON (d.dataset, d.expid, d.sca, d.fid) = (l.dataset, l.expid, l.sca, l.fid)
LEFT JOIN official o
    ON o.closed_at IS NULL AND o.product = 'sources'
    AND o.key = jsonb_build_object('dataset', l.dataset, 'expid', l.expid, 'sca', l.sca, 'fid', l.fid)
WHERE l.dataset = %(dataset)s AND l.expid = %(expid)s AND l.sca = %(sca)s AND l.fid = %(fid)s;

-- name: field_objects_and_members
-- returns: object_job, aid, ra0, dec0, nsources, source_job, sid
-- A field's official objects and their official members. An object is its
-- founding job and id; a superseded source set's members are absent.
SELECT o.job AS object_job, o.aid, o.ra0, o.dec0, o.nsources, m.source_job, m.sid
FROM objects_official o
JOIN memberships m ON m.cell = o.cell AND m.object_job = o.job AND m.aid = o.aid
WHERE o.dataset = %(dataset)s AND o.field = %(field)s
  AND EXISTS (SELECT 1 FROM official b WHERE b.closed_at IS NULL AND b.product = 'sources'
              AND b.job = m.job)
ORDER BY o.aid, m.source_job, m.sid;

-- name: object_history
-- returns: kind, mjdobs, flux, fluxerr, job, id
-- An object's official detections and the forced photometry of the packet
-- sets that carried it, once per forced id. The object is one the alerts name,
-- an xobject: its founding job and xaid. kind is 'detection' (job, id = the
-- source set and xsid; a detection the PSF fit could not fit has no flux) or
-- 'forced' (job, id = the packet set and forced_id; only sets whose forced rows
-- were loaded, [packet] forced_in_database, else they are in each set's
-- forced.parquet).
WITH members AS MATERIALIZED (
    SELECT m.source_job, m.xsid
    FROM xmemberships m
    WHERE m.object_job = %(object_job)s AND m.xaid = %(aid)s),
m AS MATERIALIZED (
    SELECT * FROM members m
    WHERE EXISTS (SELECT 1 FROM official b WHERE b.closed_at IS NULL AND b.product = 'sources'
                  AND b.job = m.source_job)),
p AS MATERIALIZED (
    SELECT DISTINCT a.job
    FROM set_alerts(ARRAY(SELECT p.job FROM packets p
                          WHERE p.source_job IN (SELECT source_job FROM members))) a
    WHERE a.object_job = %(object_job)s AND a.aid = %(aid)s)
SELECT * FROM (
    SELECT 'detection' AS kind, s.mjdobs, s.fluxfit::double precision AS flux,
           s.fluxfit::double precision / nullif(s.snrfit, 0) AS fluxerr, m.source_job AS job,
           m.xsid AS id
    FROM m
    CROSS JOIN LATERAL (SELECT * FROM xsources s
                        WHERE s.job = m.source_job AND s.xsid = m.xsid OFFSET 0) s
    UNION ALL
    (SELECT DISTINCT ON (fo.forced_id) 'forced', fo.mjdobs, fo.psf_flux, fo.psf_fluxerr, fo.job,
            fo.forced_id
     FROM forced fo
     WHERE fo.aid = %(aid)s AND fo.job IN (SELECT job FROM p)
     ORDER BY fo.forced_id, fo.job)
) history
ORDER BY mjdobs, kind, job, id;

-- name: packet_history_by_observation
-- returns: job, sid, aid, object_job, source_job, trigger_mjd, schema_version, binding
-- Every alert ever made for an image key, every version; binding is the
-- open packet binding of its set, or null for a superseded or unbound set.
WITH p AS MATERIALIZED (
    SELECT * FROM packets p
    WHERE p.dataset = %(dataset)s AND p.expid = %(expid)s AND p.sca = %(sca)s AND p.fid = %(fid)s)
SELECT p.job, a.sid, a.aid, a.object_job, a.source_job, p.trigger_mjd, p.schema_version,
       o.id AS binding
FROM set_alerts(ARRAY(SELECT job FROM p)) a
JOIN p ON p.job = a.job
LEFT JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = p.job
ORDER BY p.job, a.sid;

-- name: packet_history_by_source
-- returns: job, expid, sca, fid, aid, object_job, trigger_mjd, binding
-- Every alert triggered by one source (source set, sid), every version: of
-- the packet sets made from that source set.
SELECT p.job, p.expid, p.sca, p.fid, a.aid, a.object_job, p.trigger_mjd, o.id AS binding
FROM set_alerts(ARRAY(SELECT p.job FROM packets p WHERE p.source_job = %(source_job)s)) a
JOIN packets p ON p.job = a.job
LEFT JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = p.job
WHERE a.sid = %(sid)s
ORDER BY p.job;

-- name: packet_history_by_object
-- returns: job, expid, sca, fid, source_job, sid, object_job, trigger_mjd, binding
-- An object's alert history: every alert, every version, that carried it. Its
-- triggers are its members, so the sets are those made from its members' source
-- sets.
WITH members AS MATERIALIZED (
    SELECT DISTINCT m.source_job
    FROM xmemberships m
    WHERE m.object_job = %(object_job)s AND m.xaid = %(aid)s)
SELECT p.job, p.expid, p.sca, p.fid, a.source_job, a.sid, a.object_job, p.trigger_mjd,
       o.id AS binding
FROM set_alerts(ARRAY(SELECT p.job FROM packets p
                      WHERE p.source_job IN (SELECT source_job FROM members))) a
JOIN packets p ON p.job = a.job
LEFT JOIN official o ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = p.job
WHERE a.object_job = %(object_job)s AND a.aid = %(aid)s
ORDER BY p.trigger_mjd, p.job, a.sid;

-- name: ancestors_of_packet_set
-- returns: job, stage, run, state, bound
-- Every job a packet set descends from, nearest first by job id: its source
-- set, the source sets and window images it read, the difference jobs that
-- founded the objects each of those matched, images, the official exposures of
-- those images, PSF, reference, catalogs. Through recorded inputs, the
-- matched xobjects' founders and the exposures' official rows; a founding job a
-- difference saw and matched nothing of is in that attempt's manifest.json
-- alone. bound: whether the job holds an open binding.
WITH RECURSIVE up (job) AS (
    SELECT i.source_job FROM job_inputs i
    WHERE i.job = %(packet_job)s AND i.kind = 'input' AND i.source_job IS NOT NULL
    UNION
    SELECT e.job FROM up u CROSS JOIN LATERAL (
        SELECT i.source_job AS job FROM job_inputs i
        WHERE i.job = u.job AND i.kind = 'input' AND i.source_job IS NOT NULL
        UNION ALL
        SELECT m.object_job FROM xmemberships m WHERE m.job = u.job AND m.object_job <> u.job
        UNION ALL
        SELECT o.job FROM l2files l JOIN official o ON o.closed_at IS NULL AND o.product = 'exposures'
            AND o.key = jsonb_build_object('dataset', l.dataset, 'expid', l.expid)
        WHERE l.job = u.job) e
)
SELECT j.id AS job, j.stage, j.run, j.state,
       EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL AND o.job = j.id) AS bound
FROM up u JOIN jobs j ON j.id = u.job
ORDER BY j.id DESC;

-- name: descendants_of_reference
-- returns: job, stage, run, state, bound_products
-- Every job that read a reference image, directly or through what it
-- produced: the work a bad reference taints. A difference job passes it on by
-- its image and its source set, and by the xobjects it founded to every
-- difference that matched one. bound_products: the products
-- each still holds an open binding for (what a correction must rebind).
WITH RECURSIVE down (job) AS (
    SELECT r.job FROM refimages r WHERE r.rfid = %(rfid)s
    UNION
    SELECT e.job FROM down d CROSS JOIN LATERAL (
        SELECT i.job FROM job_inputs i WHERE i.source_job = d.job AND i.kind = 'input'
        UNION ALL
        SELECT m.job FROM xmemberships m WHERE m.object_job = d.job AND m.job <> d.job) e
)
SELECT j.id AS job, j.stage, j.run, j.state,
       array_remove(array_agg(DISTINCT o.product), NULL) AS bound_products
FROM down d
JOIN jobs j ON j.id = d.job
LEFT JOIN official o ON o.closed_at IS NULL AND o.job = j.id
GROUP BY j.id, j.stage, j.run, j.state
ORDER BY j.id;

-- name: reference_frames_of_difference
-- returns: purpose, generation, rfid, rid, expid, sca, mjdobs, position_angle
-- What the reference of one difference held: each of its frames with its time
-- and roll. purpose and generation (how many of the tile's passes the reference
-- was made from) are null for a difference and a reference made under
-- [reference.generations] rule "once". position_angle: of the frame's +y axis,
-- degrees east of north, from its CD matrix; each detector has its own offset
-- from the telescope's roll, so compare frames of one detector.
SELECT j.scope ->> 'purpose' AS purpose, (rj.scope ->> 'generation')::integer AS generation, r.rfid,
       l.rid, l.expid, l.sca, l.mjdobs,
       degrees(atan2(l.cd12, l.cd22)) + CASE WHEN atan2(l.cd12, l.cd22) < 0 THEN 360 ELSE 0 END AS position_angle
FROM diffimages d
JOIN jobs j ON j.id = d.job
JOIN refimages r ON r.rfid = d.rfid
JOIN jobs rj ON rj.id = r.job
JOIN refimimages m ON m.job = r.job AND m.rfid = r.rfid
JOIN l2files l ON l.rid = m.rid
WHERE d.job = %(difference_job)s
ORDER BY l.mjdobs, l.expid, l.sca;

-- name: failed_and_unbound_jobs
-- returns: job, run, stage, state, exit_code, refusal, was_bound, expects
-- Jobs that failed, and published jobs holding no open binding: refused
-- (refusal says why; was_bound false) or superseded (was_bound true).
-- expects: the bindings the job expected to replace.
SELECT j.id AS job, j.run, j.stage, j.state, j.exit_code, j.refusal,
       EXISTS (SELECT 1 FROM official o WHERE o.job = j.id) AS was_bound,
       (SELECT jsonb_agg(jsonb_build_object('product', e.product, 'key', e.key,
                                            'binding', e.binding))
        FROM job_inputs e WHERE e.job = j.id AND e.kind = 'expects') AS expects
FROM jobs j
WHERE j.state = 'failed'
   OR (j.state = 'published'
       AND NOT EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL AND o.job = j.id))
ORDER BY j.id;

-- name: bindings_around_group
-- returns: side, binding, product, key, job, run, survey, dataset, who, why
-- The bindings a change group closed ('before') and opened ('after').
SELECT 'before' AS side, o.id AS binding, o.product, o.key, o.job, o.run, o.survey, o.dataset,
       o.closed_by AS who, o.closed_why AS why
FROM official o WHERE o.closed_group = %(group)s
UNION ALL
SELECT 'after', o.id, o.product, o.key, o.job, o.run, o.survey, o.dataset, o.opened_by,
       o.opened_why
FROM official o WHERE o.opened_group = %(group)s
ORDER BY side DESC, binding;

--------------------------------------------------------------------------------
-- The team's twelve spatial and status shapes (R<n>: rapid_docs measurements.md, query shapes)
--------------------------------------------------------------------------------

-- name: diffimages_in_cone
-- returns: pid, expid, sca, fid, filename, status, mjdobs, l2file
-- Difference images whose centre lies within a cone, usable, in one filter
-- and an MJD window (R6). q3c index.
SELECT d.pid, d.expid, d.sca, d.fid, d.filename, d.status, l.mjdobs, l.filename AS l2file
FROM diffimages_official d
JOIN l2files_official l ON (l.dataset, l.expid, l.sca, l.fid) = (d.dataset, d.expid, d.sca, d.fid)
WHERE q3c_radial_query(d.ra0, d.dec0, %(ra)s, %(dec)s, %(radius)s)
  AND d.dataset = %(dataset)s AND d.status > 0 AND d.fid = %(fid)s
  AND l.mjdobs BETWEEN %(mjd_min)s AND %(mjd_max)s
ORDER BY l.mjdobs;

-- name: l2files_in_cone_overlapping_field
-- returns: rid, expid, sca, mjdobs, dist, filename
-- L2 files within a cone that overlap a field, usable, in one filter and an
-- MJD window, less one L2 row (R14). q3c index and the overlapfields GIN index.
SELECT l.rid, l.expid, l.sca, l.mjdobs, q3c_dist(l.ra0, l.dec0, %(ra)s, %(dec)s) AS dist,
       l.filename
FROM l2files_official l
WHERE q3c_radial_query(l.ra0, l.dec0, %(ra)s, %(dec)s, %(radius)s)
  AND l.overlapfields @> ARRAY[%(field)s]::integer[]
  AND l.dataset = %(dataset)s AND l.status > 0 AND l.fid = %(fid)s
  AND l.mjdobs BETWEEN %(mjd_min)s AND %(mjd_max)s AND l.rid <> %(exclude_rid)s
ORDER BY l.mjdobs;

-- name: diffimages_in_cone_with_reference
-- returns: pid, expid, sca, jd, checksum, rfid, reffile, refchecksum
-- Difference images near a position with the reference of their field and
-- filter, in a JD window (R16). The reference joins on its
-- scientific key, not the image's rfid. q3c index.
SELECT d.pid, d.expid, d.sca, d.jd, d.checksum, r.rfid, r.filename AS reffile,
       r.checksum AS refchecksum
FROM diffimages_official d
JOIN refimages_official r ON (r.dataset, r.field, r.fid) = (d.dataset, d.field, d.fid)
WHERE q3c_radial_query(d.ra0, d.dec0, %(ra)s, %(dec)s, %(radius)s)
  AND d.dataset = %(dataset)s AND d.jd BETWEEN %(jd_min)s AND %(jd_max)s
ORDER BY d.jd;

-- name: l2files_overlapping_fields
-- returns: rid, dateobs, sca, field, overlapfields
-- Usable L2 files overlapping any of a list of fields (R19). GIN index on
-- overlapfields.
SELECT l.rid, l.dateobs, l.sca, l.field, l.overlapfields
FROM l2files_official l
WHERE l.overlapfields && %(fields)s::integer[] AND l.dataset = %(dataset)s AND l.status > 0
ORDER BY l.dateobs, l.sca;

-- name: objects_in_cone
-- returns: aid, ra0, dec0, nsources, object_job
-- Official objects within a cone (R25; the association itself matches in
-- memory, not by this).
-- fields: the tessellation fields the cone touches (the caller's, from
-- rapidpipe.science.spatial), by which the objects' index narrows the read.
SELECT o.aid, o.ra0, o.dec0, o.nsources, o.job AS object_job
FROM objects_official o
WHERE o.field = ANY(%(fields)s::integer[]) AND q3c_radial_query(o.ra0, o.dec0, %(ra)s, %(dec)s, %(radius)s)
  AND o.dataset = %(dataset)s
ORDER BY o.aid;

-- name: chip_sources
-- returns: sid, ra, dec, fluxfit, fluxerr, filter, exptime
-- The alertable sources of one chip with band and exposure time (R2): no
-- rejecting flag, the informational bright-footprint
-- bit 16384 cleared (rapidpipe.products.diffimage.INFORMATIONAL_SOURCE_FLAGS).
SELECT s.sid, s.ra, s.dec, s.fluxfit, s.fluxerr, f.filter, e.exptime
FROM sources s
JOIN filters f ON f.fid = s.fid
LEFT JOIN exposures_official e ON (e.dataset, e.expid) = (s.dataset, s.expid)
WHERE s.flags & ~16384 = 0
  AND s.job = ANY(ARRAY(SELECT o.job FROM official o
                        WHERE o.closed_at IS NULL AND o.product = 'sources'
                          AND o.key = jsonb_build_object('dataset', %(dataset)s::text,
                              'expid', %(expid)s::integer, 'sca', %(sca)s::smallint,
                              'fid', %(fid)s::smallint)))
ORDER BY s.sid;

-- name: reference_for_field
-- returns: rfid, filename, infobits, status, nframes, cov5percent
-- The usable reference for a field and filter (R9).
SELECT r.rfid, r.filename, r.infobits, r.status, r.nframes, r.cov5percent
FROM refimages_official r
WHERE r.dataset = %(dataset)s AND r.field = %(field)s AND r.fid = %(fid)s AND r.status > 0;

-- name: l2files_for_field_in_window
-- returns: rid, expid, sca, mjdobs, dateobs
-- The L2 work list for a field and filter in an MJD window (R13).
SELECT l.rid, l.expid, l.sca, l.mjdobs, l.dateobs
FROM l2files_official l
WHERE l.dataset = %(dataset)s AND l.field = %(field)s AND l.fid = %(fid)s
  AND l.mjdobs BETWEEN %(mjd_min)s AND %(mjd_max)s AND l.status > 0
ORDER BY l.mjdobs, l.sca;

-- name: l2files_without_diffimage
-- returns: rid, expid, sca, fid, mjdobs
-- The work list: usable official L2 files with no official difference image,
-- an anti-join of two views on the image key (R22).
SELECT l.rid, l.expid, l.sca, l.fid, l.mjdobs
FROM l2files_official l
WHERE l.dataset = %(dataset)s AND l.status > 0
  AND NOT EXISTS (SELECT 1 FROM diffimages_official d
                  WHERE (d.dataset, d.expid, d.sca, d.fid) = (l.dataset, l.expid, l.sca, l.fid))
ORDER BY l.mjdobs, l.sca;

-- name: frame_counts
-- returns: field, fid, nframes
-- Fields and filters with at least a number of official L2 frames in an MJD
-- window (R17).
SELECT l.field, l.fid, count(*) AS nframes
FROM l2files_official l
WHERE l.dataset = %(dataset)s AND l.mjdobs BETWEEN %(mjd_min)s AND %(mjd_max)s
GROUP BY l.field, l.fid
HAVING count(*) >= %(min_frames)s
ORDER BY l.field, l.fid;

-- name: diffimage_by_pid
-- returns: pid, ra0, dec0, field, mjdobs, filename, binding
-- One difference image by its product id with its L2 row's time, if it is
-- official (R7, the point-lookup shape).
SELECT d.pid, d.ra0, d.dec0, d.field, l.mjdobs, d.filename, d.binding
FROM diffimages_official d
JOIN l2files_official l ON (l.dataset, l.expid, l.sca, l.fid) = (d.dataset, d.expid, d.sca, d.fid)
WHERE d.pid = %(pid)s;

-- name: l2files_with_usable_reference
-- returns: rid, expid, sca, rfid, nframes, cov5percent
-- Usable L2 files in a field and filter whose reference is usable and deep
-- enough (R15).
SELECT l.rid, l.expid, l.sca, r.rfid, r.nframes, r.cov5percent
FROM l2files_official l
JOIN refimages_official r ON (r.dataset, r.field, r.fid) = (l.dataset, l.field, l.fid)
WHERE l.dataset = %(dataset)s AND l.field = %(field)s AND l.fid = %(fid)s
  AND l.status > 0 AND r.status > 0
  AND r.nframes >= %(min_nframes)s AND r.cov5percent >= %(min_cov5percent)s
ORDER BY l.mjdobs, l.sca;
