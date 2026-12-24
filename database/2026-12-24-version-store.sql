-- The store of a version label's products (rapidpipe.vpo.products, "The store
-- and the root"; rehearsal-build task 2): the column processing_versions.store.
-- schema.sql carries it for a fresh database; this file brings an existing one
-- to it, applied once, in one transaction, as postgres. It only adds, and the
-- image that runs before it does not read it. A label there already keeps a
-- null store: the image that reads the column makes no job for such a label,
-- so a new candidate is made before that image runs the duties.

BEGIN;

ALTER TABLE processing_versions
    ADD COLUMN store text CHECK (store IN ('flight-kept', 'flight-expiring', 'other-kept', 'other-expiring'));

COMMIT;
