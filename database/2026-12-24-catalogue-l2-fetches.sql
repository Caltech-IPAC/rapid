-- The catalogue's delivered versions and the fetch duty's record in the
-- database (rapidpipe.vpo.catalogue, rapidpipe.vpo.fetch; keep-current-trim
-- task 2): the tables catalogue_l2 and fetches, which take the place of the
-- duties' reads of tables/exposures.parquet and tables/fetch.parquet in their
-- store. schema.sql carries them for a fresh database; this file brings an
-- existing one to it, applied once, in one transaction, as postgres, in the
-- database that holds arrivals, processing_versions and admissions (the
-- duties know one). It only adds two empty tables, which reach the pipeline's
-- roles through the schema's default privileges, and is safe under the image
-- that runs before it, which reads neither. Before the image that reads them
-- makes a pass, fill them once from the store's tables: rapidpipe vpo fill.

BEGIN;

-- What the catalogue duty has seen delivered (rapidpipe.vpo.catalogue): one row
-- per version of an exposure and detector that has L2, keyed as MAST's search
-- lists it, with the columns a fetch selection or an arrivals rule reads. A
-- pass inserts the versions it has not seen and changes no row. The whole
-- search row, and every row without L2, stays in the duties' store.
CREATE TABLE catalogue_l2 (
    file_set text NOT NULL,                          -- the search's fileSetName
    filedate timestamp NOT NULL,                     -- UTC, of whichever file of the set the row stands for
    product_level text NOT NULL,                     -- the levels the row lists, 2 among them
    first_seen timestamp,                            -- UTC, the poll that first listed it; null: the baseline
    program integer,
    pass integer,
    optical_element text,
    detector text,
    exposure_type text,
    exposure_start_time timestamp,                   -- UTC
    PRIMARY KEY (file_set, filedate, product_level)
);

-- The fetch duty's record (rapidpipe.vpo.fetch): one row per catalogue version
-- a selection took and a pass tried, kept, missing at source or failed, with
-- its kept copy's key and the source's identity. product_level is '' for
-- bytes no catalogue row ties to, kept under their own date. Written by the
-- duty fetch alone, a row as each version ends. No foreign key: RAPID's kept
-- copy is temporary, and this table goes with it.
CREATE TABLE fetches (
    file_set text NOT NULL,
    filedate timestamp NOT NULL,
    product_level text NOT NULL,
    selections text,                                 -- the selections that took it
    state text NOT NULL CHECK (state IN ('kept', 'missing', 'failed')),
    reason text,
    attempts integer,
    first_tried timestamp with time zone,
    last_tried timestamp with time zone,
    key text,                                        -- the kept copy, under the kept copies' root
    bytes bigint,
    sha256 text,
    confirmed boolean,
    source_bucket text,
    source_key text,
    source_bytes bigint,
    source_etag text,
    source_md5 text,
    source_stamp text,                               -- the source object's own stamp, as it gives it
    source_file_date text,                           -- the file's own meta.file_date, as read
    fetched_at timestamp with time zone,
    kept_at timestamp with time zone,
    download_s real,
    upload_s real,
    PRIMARY KEY (file_set, filedate, product_level)
);

COMMIT;
