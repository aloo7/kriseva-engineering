-- Append-only, hash-chained audit log: the design as first shipped.
-- A minimal re-implementation written for this case study (not the product code).
-- Runs on PostgreSQL 14+; tests/test_audit_log.py executes it.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE event_log (
    seq         bigserial   PRIMARY KEY,
    ts          timestamptz NOT NULL DEFAULT now(),
    event_type  text        NOT NULL,
    actor_id    text,
    payload     jsonb       NOT NULL,
    prev_hash   bytea       NOT NULL DEFAULT '\x',
    this_hash   bytea       NOT NULL DEFAULT '\x'
);

-- 1. The database refuses edits and deletes, whoever asks.
CREATE FUNCTION event_log_reject_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'event_log is append-only';
END $$;

CREATE TRIGGER event_log_no_update BEFORE UPDATE ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_reject_change();
CREATE TRIGGER event_log_no_delete BEFORE DELETE ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_reject_change();

-- 2. Every row carries the hash of the row before it.
CREATE FUNCTION event_log_chain() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    last bytea;
BEGIN
    SELECT this_hash INTO last FROM event_log ORDER BY seq DESC LIMIT 1;
    NEW.prev_hash := coalesce(last, decode(repeat('00', 32), 'hex'));   -- genesis: 32 zero bytes
    NEW.this_hash := digest(NEW.prev_hash || convert_to(NEW.payload::text, 'UTF8'), 'sha256');
    RETURN NEW;
END $$;

CREATE TRIGGER event_log_hash BEFORE INSERT ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_chain();
