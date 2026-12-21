-- The admission of arrivals at the current version (rapidpipe.vpo.products,
-- keep-current-admit task 1): three columns of processing_versions, what a
-- label binds beside its run (the image, its job definition and the
-- calibration inputs), and the table admissions with its index. schema.sql
-- carries them for a fresh database; this file brings an existing one to it,
-- applied once, in one transaction, as postgres. It only adds: the new table
-- reaches the pipeline's roles through the schema's default privileges, the
-- new columns are null on every row there is (none in dev when written).

BEGIN;

ALTER TABLE processing_versions
    ADD COLUMN job_definition text,
    ADD COLUMN image_digest text,
    ADD COLUMN calibration jsonb;

CREATE TABLE admissions (
    label text NOT NULL REFERENCES processing_versions (label),
    file_set text NOT NULL,
    delivered timestamp NOT NULL,
    admitted_at timestamp with time zone NOT NULL,
    state text NOT NULL CHECK (state IN ('admitted', 'waiting', 'working', 'finished', 'failed')),
    reason text,
    finished_at timestamp with time zone,
    changed_at timestamp with time zone NOT NULL,
    PRIMARY KEY (label, file_set, delivered),
    FOREIGN KEY (file_set, delivered) REFERENCES arrivals (file_set, delivered)
);

CREATE INDEX admissions_state_idx ON admissions (label, state);

COMMIT;
