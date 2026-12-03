-- The pipeline's database login renamed rapid_rebuild_pipeline -> rapid_pipeline
-- (adoption decisions 10 and 13, Ben, 2026-12-01): run once in the adoption
-- window, and in its rehearsal, on the running database with every client
-- fenced, before the pooler opens. It is not a schema change, and schema.sql
-- names no login. The old pipeline-write tier's login, also named
-- rapid_pipeline, is retired by it: dropped, so the name is free.
--
-- The procedure, on the database host, by an Operator whose AWS credentials
-- read both secrets and write the second ($ENV_NAME is the environment:
-- rapid in production, rtest in the rehearsal):
--
--   0. Fence: the pooler stopped and no Batch job of the pipeline running,
--      so no session is connected as either login (the file refuses if one
--      is, naming it).
--   1-3, the file: read the surviving login's credential and apply the file
--      as postgres. It checks which of the two logins exist and refuses on a
--      session of either, drops the retired rapid_pipeline if it exists,
--      renames rapid_rebuild_pipeline (its grants and memberships go with
--      it), and sets the renamed login's password to the surviving value (a
--      rename clears an MD5 password; this sets it either way). One
--      transaction: a refusal or a failure leaves the database as it was.
--
--        old=$(aws secretsmanager get-secret-value --secret-id "$ENV_NAME/db/service/rebuild-pipeline" \
--          --query SecretString --output text)
--        RAPID_PIPELINE_PASSWORD=$(jq -er .password <<<"$old") \
--          podman exec -i -e RAPID_PIPELINE_PASSWORD --user postgres rapid-postgres \
--          psql -U postgres -d rapid -X -v ON_ERROR_STOP=1 < database/2026-12-01-pipeline-role.sql
--
--   4. Move the credential (decision 13): the surviving value becomes the
--      current version of the imported secret, with the new username; its
--      retired value stays as the previous version (put-secret-value moves
--      AWSPREVIOUS to it).
--
--        aws secretsmanager put-secret-value --secret-id "$ENV_NAME/db/service/pipeline" \
--          --secret-string "$(jq -c '.username = "rapid_pipeline"' <<<"$old")"
--        unset old
--
--   5. Log in as rapid_pipeline with the destination secret's current value,
--      over the container's loopback (a password login, not peer), before the
--      pooler opens; it prints rapid_pipeline:
--
--        PGPASSWORD=$(aws secretsmanager get-secret-value --secret-id "$ENV_NAME/db/service/pipeline" \
--          --query SecretString --output text | jq -er .password) \
--          podman exec -i -e PGPASSWORD rapid-postgres \
--          psql -h 127.0.0.1 -U rapid_pipeline -d rapid -XAtc 'SELECT current_user'
--
-- A second application finds rapid_rebuild_pipeline absent and rapid_pipeline
-- holding the pipeline's EXECUTE on create_field_child, says so and only sets
-- the password again. DROP OWNED reaches this database only: if the retired
-- login holds privileges in another database of the cluster, DROP ROLE fails,
-- naming it, and nothing is changed; that is done by hand there first.

\getenv pipeline_password RAPID_PIPELINE_PASSWORD
\if :{?pipeline_password}
\else
DO $$ BEGIN RAISE EXCEPTION 'pipeline-role: RAPID_PIPELINE_PASSWORD is not set; nothing done'; END $$;
\endif

BEGIN;

DO $$
DECLARE
    source_exists boolean := EXISTS (SELECT FROM pg_roles WHERE rolname = 'rapid_rebuild_pipeline');
    target_exists boolean := EXISTS (SELECT FROM pg_roles WHERE rolname = 'rapid_pipeline');
    sessions text;
BEGIN
    RAISE NOTICE 'pipeline-role: rapid_rebuild_pipeline %, rapid_pipeline %',
        CASE WHEN source_exists THEN 'exists' ELSE 'absent' END,
        CASE WHEN target_exists THEN 'exists' ELSE 'absent' END;
    SELECT string_agg(format('%s (pid %s)', usename, pid), ', ') INTO sessions
      FROM pg_stat_activity WHERE usename IN ('rapid_rebuild_pipeline', 'rapid_pipeline');
    IF sessions IS NOT NULL THEN
        RAISE EXCEPTION 'pipeline-role: connected as %; fence the clients first; nothing done', sessions;
    END IF;
    IF NOT source_exists THEN
        IF target_exists AND has_function_privilege('rapid_pipeline', 'create_field_child(text,integer)', 'EXECUTE') THEN
            RAISE NOTICE 'pipeline-role: already renamed (rapid_pipeline holds the pipeline''s grants); the password only';
            RETURN;
        END IF;
        RAISE EXCEPTION 'pipeline-role: rapid_rebuild_pipeline is absent and rapid_pipeline does not hold its grants; nothing done';
    END IF;
    IF target_exists THEN
        REASSIGN OWNED BY rapid_pipeline TO CURRENT_USER;
        DROP OWNED BY rapid_pipeline;
        DROP ROLE rapid_pipeline;
        RAISE NOTICE 'pipeline-role: the retired rapid_pipeline dropped';
    END IF;
    ALTER ROLE rapid_rebuild_pipeline RENAME TO rapid_pipeline;
    RAISE NOTICE 'pipeline-role: rapid_rebuild_pipeline renamed rapid_pipeline';
END
$$;

ALTER ROLE rapid_pipeline LOGIN PASSWORD :'pipeline_password';

COMMIT;
