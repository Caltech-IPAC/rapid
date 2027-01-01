-- An image the reference rule "doubling" does not search ends in a state of its
-- own (rapidpipe.vpo.products, "Under the rule doubling"; generations-in-label
-- task 1): the CHECKs of admissions.state and admissions.injected_state take
-- 'not searched' too. schema.sql carries them for a fresh database; this file
-- brings an existing one to it, applied once, in one transaction, as postgres.
-- It only widens what the two columns may hold, so no stored row changes and an
-- image that does not know the state is unaffected. It needs
-- 2026-12-31-label-two-runs.sql applied before it, and nothing need stop
-- meanwhile. An image that writes the state (this change's and later) needs it
-- applied before a label is made at that rule.

BEGIN;

ALTER TABLE admissions
    DROP CONSTRAINT admissions_state_check,
    ADD CONSTRAINT admissions_state_check
        CHECK (state IN ('admitted', 'waiting', 'working', 'finished', 'not searched', 'failed')),
    DROP CONSTRAINT admissions_injected_state_check,
    ADD CONSTRAINT admissions_injected_state_check
        CHECK (injected_state IN ('admitted', 'waiting', 'working', 'finished', 'not searched', 'failed'));

COMMIT;
