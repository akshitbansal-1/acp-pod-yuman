CREATE TABLE events (
    id text PRIMARY KEY,
    seq bigserial NOT NULL UNIQUE,
    type text NOT NULL,
    source text NOT NULL,
    subject text,
    service text,
    time timestamptz NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    envelope jsonb NOT NULL
);
CREATE INDEX events_received ON events(received_at DESC);

CREATE TABLE changes (
    id bigserial PRIMARY KEY,
    event_id text REFERENCES events(id),
    kind text NOT NULL,
    service text,
    track text,
    version text,
    revision text,
    dag_ids jsonb NOT NULL DEFAULT '[]',
    at timestamptz NOT NULL,
    dedup_key text,
    duplicate_of bigint REFERENCES changes(id)
);
CREATE INDEX changes_at ON changes(at DESC);
CREATE INDEX changes_dedup ON changes(dedup_key, at DESC);
CREATE UNIQUE INDEX changes_event ON changes(event_id) WHERE event_id IS NOT NULL;

CREATE TABLE runs (
    id text PRIMARY KEY,
    seq bigserial NOT NULL UNIQUE,
    playbook text NOT NULL,
    service text,
    status text NOT NULL,
    verdict text,
    trigger_event_id text REFERENCES events(id),
    profile_ref jsonb,
    profile_snapshot jsonb,
    evidence_seq integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    data jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX runs_service ON runs(service, created_at DESC);

CREATE TABLE verify_rounds (
    run_id text NOT NULL REFERENCES runs(id),
    n integer NOT NULL,
    at timestamptz NOT NULL,
    status text NOT NULL,
    results jsonb NOT NULL,
    PRIMARY KEY(run_id, n)
);

CREATE TABLE jobs (
    id text PRIMARY KEY,
    kind text NOT NULL,
    run_id text REFERENCES runs(id),
    payload jsonb NOT NULL DEFAULT '{}',
    due_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'leased', 'done', 'failed', 'cancelled')),
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3,
    lease_owner text,
    lease_until timestamptz,
    last_error text,
    unique_key text
);
CREATE UNIQUE INDEX jobs_unique_key ON jobs(unique_key) WHERE unique_key IS NOT NULL;
CREATE INDEX jobs_due ON jobs(due_at) WHERE status IN ('queued', 'leased');

CREATE SEQUENCE incident_seq;
CREATE TABLE incidents (
    id text PRIMARY KEY,
    name text NOT NULL,
    fingerprint text NOT NULL,
    severity text NOT NULL,
    service text,
    status text NOT NULL DEFAULT 'open',
    opened_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    alert jsonb NOT NULL
);
CREATE UNIQUE INDEX incidents_open_fingerprint ON incidents(fingerprint) WHERE status='open';
CREATE TABLE incident_notes (
    id bigserial PRIMARY KEY,
    incident_id text NOT NULL REFERENCES incidents(id),
    kind text NOT NULL,
    run_id text REFERENCES runs(id),
    markdown text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX incident_note_run ON incident_notes(incident_id, kind, run_id)
    WHERE run_id IS NOT NULL;

CREATE TABLE notifications (
    id text PRIMARY KEY,
    title text NOT NULL,
    severity text NOT NULL,
    markdown text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    delivery_error text
);
CREATE TABLE feedback (
    id bigserial PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id),
    rating text NOT NULL,
    comment text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE llm_usage (
    id bigserial PRIMARY KEY,
    run_id text NOT NULL UNIQUE REFERENCES runs(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE dag_alerts (
    fingerprint text PRIMARY KEY,
    emitted_at timestamptz NOT NULL,
    active boolean NOT NULL,
    payload jsonb NOT NULL
);
