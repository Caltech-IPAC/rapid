-- Injected copies (rapidpipe.vpo.injected_copies; twin-supply task 3): the
-- column processing_versions.injected and the table injected_copies with its
-- index. schema.sql carries them for a fresh database; this file brings an
-- existing one to it, applied once, in one transaction, as postgres. It only
-- adds: a null column, which changes no stored row, and one table, which reaches
-- the pipeline's roles through the schema's default privileges. It needs
-- nothing applied before it, and nothing need stop meanwhile. An image that
-- reads the column (this change's and later) needs it applied first.

BEGIN;

ALTER TABLE processing_versions
    ADD COLUMN injected text;                        -- the synthetic catalogue's version its arrivals are copied with; null: none

-- The injected-copies duty's record (rapidpipe.vpo.injected_copies): one row per
-- arrival and version of the synthetic catalogue, from the first pass that
-- worked on it. state is waiting (its source catalogue is not to be had),
-- drawn (its sources are drawn and no render is submitted), rendering
-- (batch_job_id names the render), failed (reason) or made: copy_url and
-- truth_url name the copy and its truth, and the row never changes again.
-- outline is the sky the frame closed to every later draw, the four
-- [ra, dec] corners rapidpipe.science.injection.catalogue.outline gives, and
-- fields the sky tiles it reaches; both are written before the frame's
-- sources are, and never changed. sources counts those it drew, null until
-- their file is written. Written by the duty alone. No foreign key, as
-- arrivals has none.
CREATE TABLE injected_copies (
    version text NOT NULL,                           -- the catalogue's (processing_versions.injected)
    file_set text NOT NULL,
    delivered timestamp NOT NULL,                    -- (file_set, delivered) is an arrivals row's key
    state text NOT NULL CHECK (state IN ('waiting', 'drawn', 'rendering', 'failed', 'made')),
    reason text,                                     -- why it is waiting or failed
    changed_at timestamp with time zone NOT NULL,    -- when state was last written
    kept_url text,                                   -- the kept copy it was drawn on and is made from
    outline jsonb,
    fields integer[],
    sources integer,
    batch_job_id text,                               -- its latest render
    renders integer DEFAULT 0 NOT NULL,              -- how many were submitted
    copy_url text,
    truth_url text,
    made_at timestamp with time zone,                -- when the copy was written
    PRIMARY KEY (version, file_set, delivered),
    CHECK ((state = 'made') = (copy_url IS NOT NULL AND truth_url IS NOT NULL AND made_at IS NOT NULL)),
    CHECK ((outline IS NULL) = (fields IS NULL))
);

CREATE INDEX injected_copies_fields_idx ON injected_copies USING gin (fields);

COMMIT;
