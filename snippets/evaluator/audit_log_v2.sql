-- Append-only, hash-chained audit log: the design after review.
-- A minimal re-implementation written for this case study (not the product code).
-- Runs on PostgreSQL 14+; tests/test_audit_log.py executes it.
--
-- What changed from v1, and why:
--   * the hash covers every column a reader relies on, not just the payload;
--   * a one-row chain head, locked FOR UPDATE, serialises writers, so two
--     concurrent inserts can no longer read the same previous hash and fork;
--   * TRUNCATE is refused as well as UPDATE and DELETE;
--   * the application role may only INSERT and SELECT and does not own the
--     table, so it cannot disable the triggers;
--   * verification recomputes every digest instead of only checking links;
--   * the SECURITY DEFINER trigger pins search_path to pg_catalog, pg_temp and
--     schema-qualifies every object it touches, and PUBLIC may not EXECUTE it.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE event_log (
    pos         bigint      PRIMARY KEY,            -- gapless chain position, set by the trigger
    ts          timestamptz NOT NULL DEFAULT now(),
    event_type  text        NOT NULL,
    actor_id    text,
    payload     jsonb       NOT NULL,
    prev_hash   bytea       NOT NULL,
    this_hash   bytea       NOT NULL
);

CREATE TABLE event_log_head (
    id    int    PRIMARY KEY CHECK (id = 1),
    pos   bigint NOT NULL,
    hash  bytea  NOT NULL
);
INSERT INTO event_log_head VALUES (1, 0, decode(repeat('00', 32), 'hex'));

-- The bytes that get hashed: a canonical JSON object of every column but the hashes.
CREATE FUNCTION event_log_canonical(pos bigint, ts timestamptz, event_type text,
                                    actor_id text, payload jsonb) RETURNS bytea
LANGUAGE sql IMMUTABLE AS $$
    SELECT convert_to(jsonb_build_object(
        'pos', pos,
        'ts', to_char(ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
        'event_type', event_type,
        'actor_id', actor_id,
        'payload', payload)::text, 'UTF8')
$$;

CREATE FUNCTION event_log_reject_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'event_log is append-only';
END $$;

CREATE TRIGGER event_log_no_update BEFORE UPDATE ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_reject_change();
CREATE TRIGGER event_log_no_delete BEFORE DELETE ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_reject_change();
CREATE TRIGGER event_log_no_truncate BEFORE TRUNCATE ON event_log
    FOR EACH STATEMENT EXECUTE FUNCTION event_log_reject_change();

CREATE FUNCTION event_log_chain() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE
    head public.event_log_head%ROWTYPE;
BEGIN
    -- Row lock held until commit: the next writer waits here, then sees our hash.
    SELECT * INTO head FROM public.event_log_head WHERE id = 1 FOR UPDATE;
    NEW.pos       := head.pos + 1;
    NEW.ts        := pg_catalog.date_trunc('microseconds', coalesce(NEW.ts, pg_catalog.now()));
    NEW.prev_hash := head.hash;
    -- Built-in sha256() gives the same bytes as pgcrypto's digest(x, 'sha256'),
    -- without depending on which schema the extension was installed in.
    NEW.this_hash := pg_catalog.sha256(NEW.prev_hash
                            || public.event_log_canonical(NEW.pos, NEW.ts, NEW.event_type, NEW.actor_id, NEW.payload));
    UPDATE public.event_log_head SET pos = NEW.pos, hash = NEW.this_hash WHERE id = 1;
    RETURN NEW;
END $$;

-- Only the owner may call it; the trigger still fires for every role that may
-- INSERT, because PostgreSQL checks EXECUTE when the trigger is created, not
-- each time it fires. No other role needs a grant.
REVOKE EXECUTE ON FUNCTION event_log_chain() FROM PUBLIC;

CREATE TRIGGER event_log_hash BEFORE INSERT ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_chain();

-- Returns nothing when the chain is intact, otherwise the first broken position and why.
CREATE FUNCTION event_log_verify() RETURNS TABLE (pos bigint, problem text)
LANGUAGE sql STABLE AS $$
    WITH rows AS (
        SELECT e.pos, e.prev_hash, e.this_hash,
               lag(e.this_hash, 1, decode(repeat('00', 32), 'hex')) OVER (ORDER BY e.pos) AS expected_prev,
               row_number() OVER (ORDER BY e.pos) AS expected_pos,
               digest(e.prev_hash || event_log_canonical(e.pos, e.ts, e.event_type, e.actor_id, e.payload),
                      'sha256') AS recomputed
        FROM event_log e
    ), problems AS (
        SELECT r.pos, CASE
                   WHEN r.pos <> r.expected_pos          THEN 'gap in positions'
                   WHEN r.prev_hash <> r.expected_prev   THEN 'link broken'
                   WHEN r.this_hash <> r.recomputed      THEN 'row content changed'
               END AS problem
        FROM rows r
        UNION ALL
        SELECT h.pos, 'head does not match the last row'
        FROM event_log_head h
        LEFT JOIN LATERAL (SELECT e.pos, e.this_hash FROM event_log e ORDER BY e.pos DESC LIMIT 1) last ON true
        WHERE h.pos <> coalesce(last.pos, 0)
           OR h.hash <> coalesce(last.this_hash, decode(repeat('00', 32), 'hex'))
    )
    SELECT p.pos, p.problem FROM problems p WHERE p.problem IS NOT NULL ORDER BY p.pos LIMIT 1
$$;

-- Least privilege: the application can append and read, nothing else.
-- (Run as the owning role; `app` is the role the API connects as.)
--   REVOKE ALL ON event_log, event_log_head FROM app;
--   GRANT SELECT, INSERT ON event_log TO app;
--   GRANT SELECT ON event_log_head TO app;
