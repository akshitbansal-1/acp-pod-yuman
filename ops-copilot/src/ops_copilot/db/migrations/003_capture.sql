CREATE TABLE capture_cursors (
    plugin text NOT NULL,
    key text NOT NULL,
    value jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(plugin, key)
);

CREATE TABLE capture_status (
    plugin text PRIMARY KEY,
    mode text NOT NULL,
    last_event_at timestamptz,
    last_error text,
    heartbeat_at timestamptz NOT NULL DEFAULT now()
);
