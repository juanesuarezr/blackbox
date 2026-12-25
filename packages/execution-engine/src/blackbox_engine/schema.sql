-- Applied by Store.migrate() with search_path set to the target schema.
-- json, not jsonb: replay must return exactly what was stored, and jsonb reorders keys,
-- turns 1e22 into an integer and rejects \u0000.
-- Free text (error, reason, decided_by, note) is json too: text cannot hold every Python string.

CREATE TABLE IF NOT EXISTS runs (
    run_id           text PRIMARY KEY,
    agent            text NOT NULL,
    input            json NOT NULL,
    labels           json NOT NULL,
    status           text NOT NULL DEFAULT 'PENDING',
    result           json,
    error            json, -- a string, see above
    lease_owner      text,
    lease_epoch      integer NOT NULL DEFAULT 0,
    lease_expires_at timestamptz,
    wake_at          timestamptz,
    next_seq         bigint NOT NULL DEFAULT 1,
    created_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS events (
    run_id   text NOT NULL REFERENCES runs,
    seq      bigint NOT NULL,
    type     text NOT NULL,
    position integer,
    data     json NOT NULL,
    at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS operations (
    tool          text NOT NULL,
    business_key  text NOT NULL,
    run_id        text NOT NULL REFERENCES runs,
    position      integer NOT NULL,
    args_hash     text NOT NULL,
    status        text NOT NULL,
    result        json,
    generation    integer NOT NULL DEFAULT 1,
    attempts      integer NOT NULL DEFAULT 1,
    first_sent_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_sent_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tool, business_key)
);

CREATE TABLE IF NOT EXISTS approvals (
    id           text PRIMARY KEY,
    run_id       text NOT NULL REFERENCES runs,
    position     integer NOT NULL,
    kind         text NOT NULL,
    tool         text NOT NULL,
    business_key text, -- the operation this decision resolves, if any
    args         json NOT NULL,
    reason       json NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
    approved     boolean,
    decided_by   json,
    decided_at   timestamptz,
    note         json,
    result       json
);
CREATE INDEX IF NOT EXISTS approvals_by_run ON approvals (run_id, position);
