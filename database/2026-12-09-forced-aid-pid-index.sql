-- The forced children's object index on (aid, pid) in place of (aid), for
-- the packet stage's reuse read (rapidpipe/stages/packet.py, REUSE_SQL): it
-- probes each child once per alerted object for that object's rows on the
-- window's images. aid is a hash of position, so every run and dataset of
-- the same sky has rows of the object in the child; on (aid) the probe
-- visits each of them on the heap and drops those of other images by pid,
-- on (aid, pid) it reads their index entries and visits only the window's.
-- The index replaces the old one rather than joining it: schema.sql carries
-- only (aid, pid), which serves an aid-only probe as well (queries.sql's
-- object_history), nothing in the repository names forced_aid_idx, and
-- keeping both would load every packet set's rows into two indexes.
--
-- The parent's index is dropped and made again; each child forced_<field>
-- made LIKE the parent INCLUDING INDEXES has its own copy, which the parent's
-- DROP INDEX does not reach, so each child's (aid) index is found by its
-- column and dropped here, and its (aid, pid) index made under the name
-- LIKE gives it, forced_<field>_aid_pid_idx. A child made after this file
-- takes the new index from the parent.
--
-- Apply it after 2026-12-07-xsources-xfit.sql, once, in one transaction, as
-- postgres, with no packet job running, after flight-kepler-9 is deleted,
-- when the children are nearly empty: DROP INDEX locks each child against
-- reads and writes, and CREATE INDEX reads the whole child to build, both
-- until the file commits. On the children as they stood on 2026-12-09
-- (352 children, 2.50 billion rows, 439 GB of heap, 566 GB with indexes,
-- 23.8 GB of it the aid indexes) it would read all 439 GB and sort 2.5
-- billion entries while no packet job could read or publish, and write
-- indexes larger than the aid ones: an entry of 12 key bytes against 8,
-- and fewer equal keys for btree deduplication to fold (the aid index holds
-- about 9.5 bytes a row because an object's rows share one aid), so
-- unmeasured, about two to three times 23.8 GB. Its time there was not
-- measured either. A second application fails at the first DROP INDEX
-- (forced_aid_idx is gone) and changes nothing.

BEGIN;

DROP INDEX forced_aid_idx;
CREATE INDEX forced_aid_pid_idx ON forced (aid, pid);

DO $$
DECLARE
    child record;
    old regclass;
BEGIN
    FOR child IN SELECT c.oid::regclass AS rel, c.relname FROM pg_inherits h
                 JOIN pg_class c ON c.oid = h.inhrelid
                 WHERE h.inhparent = 'public.forced'::regclass ORDER BY c.relname LOOP
        FOR old IN SELECT i.indexrelid::regclass FROM pg_index i
                   WHERE i.indrelid = child.rel AND i.indnkeyatts = 1 AND NOT i.indisunique
                   AND i.indkey[0] = (SELECT a.attnum FROM pg_attribute a
                                      WHERE a.attrelid = child.rel AND a.attname = 'aid') LOOP
            EXECUTE format('DROP INDEX %s', old);
        END LOOP;
        EXECUTE format('CREATE INDEX %I ON %s (aid, pid)', child.relname || '_aid_pid_idx', child.rel);
    END LOOP;
END
$$;

COMMIT;
