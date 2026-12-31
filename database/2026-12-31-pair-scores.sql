-- The score of a label's pairs of images (rapidpipe.vpo.injected_score;
-- twin-label task 5): the tables pair_scores and opportunity_scores.
-- schema.sql carries them for a fresh database; this file brings an existing
-- one to it, applied once, in one transaction, as postgres. It only adds: two
-- tables, which reach the pipeline's roles through the schema's default
-- privileges. It needs 2026-12-31-label-two-runs.sql applied before it, and
-- nothing need stop meanwhile. The duty injected-score needs it applied first.

BEGIN;

-- The injected-score duty's record (rapidpipe.vpo.injected_score): one row per
-- pair, one arrival's image on the two sides of a label that has an injected
-- one, scored once each side has ended. The two changed_at are the admissions
-- row's when it was scored: where either differs now, a side was tried again
-- since, and the pair is scored again and its rows replaced. unpaired says why
-- the pair counts in no rate; twin_alerts are the real-bogus scores of the
-- delivered image's alerts, null for an alert without one, from which a cut is
-- worked out over whatever images are asked for. Written by the duty alone.
-- No foreign key, as admissions has none.
CREATE TABLE pair_scores (
    label text NOT NULL,                             -- (label, file_set) names one admissions row
    file_set text NOT NULL,
    scored_at timestamp with time zone NOT NULL,
    changed_at timestamp with time zone NOT NULL,
    injected_changed_at timestamp with time zone NOT NULL,
    unpaired text,                                   -- null: paired
    twin_alerts real[],                              -- null: its delivered side made none to read
    PRIMARY KEY (label, file_set)
);

-- One row per opportunity of a scored pair: a synthetic source on an image that
-- covers it (rapidpipe.science.injection.score, which defines the outcomes). A
-- pair's rows are written and replaced with its row above, in one transaction.
CREATE TABLE opportunity_scores (
    label text NOT NULL,
    file_set text NOT NULL,
    src_id bigint NOT NULL,                          -- the synthetic catalogue's
    kind text NOT NULL,
    placement text NOT NULL,
    control boolean NOT NULL,                        -- steady, or a change within the image's noise: nothing to find
    detected boolean NOT NULL,
    alerted boolean NOT NULL,                        -- an alert was made of it, held by the quality gate or not
    outcome text NOT NULL,
    change_njy double precision,                     -- expected, against the reference's frames; null: no reference covers it
    measured_njy double precision,                   -- null: not detected
    rb real,                                         -- the detection's real-bogus score
    PRIMARY KEY (label, file_set, src_id)
);

COMMIT;
