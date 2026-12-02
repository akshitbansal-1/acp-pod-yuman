CREATE TABLE profiles (
    id bigserial PRIMARY KEY,
    kind text NOT NULL,
    name text,
    source text NOT NULL,
    path text NOT NULL,
    ref text NOT NULL,
    content_hash text NOT NULL,
    spec jsonb NOT NULL,
    valid boolean NOT NULL,
    errors jsonb NOT NULL DEFAULT '[]',
    loaded_at timestamptz NOT NULL DEFAULT now(),
    is_latest boolean NOT NULL DEFAULT true,
    UNIQUE(source, path, content_hash)
);
CREATE UNIQUE INDEX profiles_latest_path ON profiles(source, path) WHERE is_latest;
CREATE INDEX profiles_service ON profiles(name, loaded_at DESC);
