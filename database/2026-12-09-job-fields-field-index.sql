-- The publisher's reconcile read by founding job (rapid_docs foundation.md,
-- "Two epochs in flight"): an index on job_fields by table and field, and the
-- three functions that read the dataset's objects or xobjects in a difference
-- job's locked fields founded by jobs outside its recorded read, through
-- job_fields. schema.sql carries them for a fresh database; this file brings
-- an existing one to it, applied once, in one transaction, as postgres. It
-- only adds: no table, row or existing function changes, so the release
-- running before it is unaffected, and the release that calls
-- objects_unseen and xobjects_unseen needs it applied first. Apply it with no
-- run in flight: CREATE INDEX holds job_fields against writes while it builds
-- (26 MB on SMDC, 2026-12-09), and every publisher writes job_fields. The
-- functions reach the pipeline's roles through PUBLIC's EXECUTE, as
-- objects_in does.

BEGIN;

CREATE INDEX job_fields_field_idx ON job_fields (parent, field, job);

-- field_dataset_rows of the jobs other than `own` and `seen` only: the
-- publisher's reconcile read, the dataset's objects in a difference job's
-- locked fields founded by jobs outside its recorded read. The founding jobs
-- of each field come from job_fields, which the publisher writes in the
-- transaction that loads a job's rows, so a row in a field's child always has
-- its job's entry for that field; they are cut to the dataset's by each job's
-- run (a job's objects carry its run's dataset), and each child is then read
-- by job, with the dataset's filter kept. The work follows what was founded
-- outside the read, where field_dataset_rows with the jobs filtered by its
-- caller held the dataset's whole catalog of those fields (run 313,
-- 2026-12-05). One statement, so one snapshot, as the function is STABLE.
CREATE FUNCTION field_unseen_rows(parent anyelement, fields integer[], dataset text,
                                  own bigint, seen bigint[])
RETURNS SETOF anyelement
LANGUAGE plpgsql STABLE AS $$
DECLARE
    tab text := (SELECT t.typname FROM pg_type t WHERE t.oid = pg_typeof(parent));
    filed integer;
    founders bigint[];
    child text;
BEGIN
    FOR filed, founders IN
        SELECT f.field, array_agg(f.job)
        FROM job_fields f
        JOIN jobs j ON j.id = f.job
        JOIN runs r ON r.id = j.run
        WHERE f.parent = tab AND f.field = ANY(fields)
          AND r.dataset = field_unseen_rows.dataset
          AND f.job <> own AND NOT f.job = ANY(seen)
        GROUP BY f.field ORDER BY f.field
    LOOP
        child := field_child_name(tab, filed);
        CONTINUE WHEN to_regclass('public.' || quote_ident(child)) IS NULL;
        RETURN QUERY EXECUTE format('SELECT * FROM public.%I WHERE job = ANY($1) AND dataset = $2',
                                    child)
            USING founders, dataset;
    END LOOP;
END
$$;

CREATE FUNCTION objects_unseen(fields integer[], dataset text, own bigint, seen bigint[])
RETURNS SETOF objects
LANGUAGE sql STABLE AS $$
    SELECT * FROM field_unseen_rows(NULL::objects, fields, dataset, own, seen) $$;
CREATE FUNCTION xobjects_unseen(fields integer[], dataset text, own bigint, seen bigint[])
RETURNS SETOF xobjects
LANGUAGE sql STABLE AS $$
    SELECT * FROM field_unseen_rows(NULL::xobjects, fields, dataset, own, seen) $$;

COMMIT;
