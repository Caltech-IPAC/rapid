-- The scope record (rapidpipe.vpo.scope; scope-record task 2): the table
-- scope_entries with its index. schema.sql carries it for a fresh database;
-- this file brings an existing one to it, applied once, in one transaction, as
-- postgres. It only adds one table, which reaches the pipeline's roles through
-- the schema's default privileges; no existing table or row changes. It needs
-- nothing applied before it, and nothing need stop meanwhile: the table starts
-- empty and no duty reads it until an image that does is promoted.

BEGIN;

-- The scope record (rapidpipe.vpo.scope): which delivered L2 this environment
-- fetches and processes, as named entries a person adds and ends by command
-- (rapidpipe vpo scope add, end, show), with no code release. An entry has one
-- set of conditions (program, filter, detector and exposure_type, each a list
-- of accepted values, and exposure_start_after, _before and _at_or_before,
-- UTC), read two ways: the fetch duty keeps every version the conditions of
-- any entry marking process match, and the arrivals duty marks by the first
-- entry in order (position, then added_at) whose conditions match, among the
-- shipped rules where an environment's own rules sit, under the entry's name
-- and rule_date; an entry that marks process does so only for a file set's
-- first version with a kept copy. An entry is in force from added_at until
-- ended_at, null while it is. It is never edited: a command ends it, writing
-- the three ended columns once, and another is added. Rows are never deleted,
-- so what was in force at any time is a query. One entry of a name is in
-- force at a time.
CREATE TABLE scope_entries (
    name text NOT NULL,                              -- the name its marks carry (arrivals.rule)
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    mark text NOT NULL CHECK (mark IN ('process', 'hold')),
    conditions jsonb NOT NULL,
    position double precision NOT NULL,              -- its place in the order the marks are decided, lowest first
    rule_date date NOT NULL,                         -- the date its marks carry (arrivals.rule_date)
    added_by text NOT NULL,
    added_why text NOT NULL,
    ended_at timestamp with time zone,               -- null: in force
    ended_by text,
    ended_why text,
    PRIMARY KEY (name, added_at),
    CHECK ((ended_at IS NULL) = (ended_by IS NULL) AND (ended_at IS NULL) = (ended_why IS NULL))
);

CREATE UNIQUE INDEX scope_entries_one_in_force ON scope_entries (name) WHERE ended_at IS NULL;

COMMIT;
