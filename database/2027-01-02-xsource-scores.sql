-- The scores of the scorers a run names beside RuBR-AT
-- (rapidpipe.science.difference.scorers; packet-scores task 1): the table
-- xsource_scores. schema.sql carries it for a fresh database; this file brings
-- an existing one to it, applied once, in one transaction, as postgres. It only
-- adds: one table, divided by sky into the 64 pieces every such table has,
-- which reaches the pipeline's roles through the schema's default privileges.
-- It needs no other file applied before it, and nothing need stop meanwhile. A
-- run whose [difference] scorers names one needs it applied first.

BEGIN;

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

DO $$
BEGIN
    FOR piece IN 0 .. 63 LOOP
        EXECUTE format('CREATE TABLE %I PARTITION OF xsource_scores FOR VALUES WITH (MODULUS 64, REMAINDER %s)',
                       'xsource_scores_' || to_char(piece, 'FM000'), piece);
    END LOOP;
END
$$;

COMMIT;
