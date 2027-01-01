-- surveys: the id of RAPID's own simulations, (-5, 'RAPID sims', 'SIM'), which
-- the dataset overlay rapidpipe/settings/datasets/rapid-sims.toml sets on
-- every exposure it takes in. schema.sql carries the row for a fresh database;
-- this file brings an existing one to it, applied once, in one transaction, as
-- postgres. It only adds one row and leaves a row already there as it is. No
-- image needs it first: intake writes an id that has no surveys row, with a
-- warning.

BEGIN;

INSERT INTO surveys (program_id, program_title, category) VALUES
    (-5, 'RAPID sims', 'SIM')
ON CONFLICT (program_id) DO NOTHING;

COMMIT;
