-- Alerts sent once per image and topic (rapidpipe.foundation.publish_kafka,
-- keep-current-send-once task 1): the column processing_versions.topic, where
-- a version label's alerts go (null: nowhere), and the table alert_sends, the
-- record of sends. schema.sql carries them for a fresh database; this file
-- brings an existing one to it, applied once, in one transaction, as postgres.
-- It only adds, and is safe under the image that runs before it: that image
-- reads neither, the column is null on every label there is and the table is
-- empty. The table reaches the pipeline's roles through the schema's default
-- privileges. Under the image that reads them, a label with a null topic sends
-- nothing, so apply this and name the current label's topic (rapidpipe vpo
-- current LABEL --topic T) before that image runs where alerts are sent.

BEGIN;

ALTER TABLE processing_versions
    ADD COLUMN topic text;

CREATE TABLE alert_sends (
    dataset text DEFAULT '' NOT NULL,                -- '' for a version label's set, else the set's dataset
    file_set text NOT NULL,
    topic text NOT NULL,
    job bigint NOT NULL,                             -- the packet set sent
    label text,                                      -- the set's version label, when its run has one
    sender text NOT NULL CHECK (sender IN ('job', 'sweep', 'copy')),
    claimed_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,                -- null: claimed, not known sent
    kafka_partition integer,
    kafka_first_offset bigint,
    kafka_last_offset bigint,
    PRIMARY KEY (dataset, file_set, topic)
);

COMMIT;
