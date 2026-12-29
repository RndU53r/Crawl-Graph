-- Store schema version 1. Source of truth; Markdown, graph.json and graph.html are rebuilt from it.
-- Times are UTC ISO-8601 text. Booleans are 0/1. The full-text table is created from code.
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT INTO meta VALUES ('schema_version', '1');

CREATE TABLE sources (
  source_id   TEXT PRIMARY KEY,
  kind        TEXT NOT NULL,                    -- checked against the registry in code
  root_ref    TEXT NOT NULL,
  version_ref TEXT,
  config_json TEXT NOT NULL DEFAULT '{}',
  created_at  TEXT NOT NULL,
  UNIQUE (kind, root_ref)
);

CREATE TABLE nodes (
  node_id       TEXT PRIMARY KEY,
  node_key      TEXT NOT NULL UNIQUE,
  source_id     TEXT NOT NULL REFERENCES sources(source_id),
  kind          TEXT NOT NULL CHECK (kind IN ('page','pdf','json','file','repo','other')),
  fetch_ref     TEXT NOT NULL,
  title         TEXT,
  description   TEXT,
  status        TEXT NOT NULL CHECK (status IN
                ('discovered','approved','fetching','fetched','failed','blocked','needs_login','skipped','dismissed')),
  status_reason TEXT,
  origin        TEXT NOT NULL CHECK (origin IN ('user','link','container')),
  access        TEXT NOT NULL DEFAULT 'public' CHECK (access IN ('public','private')),
  depth         INTEGER NOT NULL DEFAULT 0,
  note_path     TEXT UNIQUE,
  current_snapshot_id INTEGER,
  attempts      INTEGER NOT NULL DEFAULT 0,
  lease_until   TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX idx_nodes_status ON nodes(status);
CREATE INDEX idx_nodes_source ON nodes(source_id);

CREATE TABLE aliases (
  alias_key  TEXT PRIMARY KEY,
  node_id    TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  reason     TEXT NOT NULL CHECK (reason IN ('redirect','canonical','repo_blob','user')),
  created_at TEXT NOT NULL
);

CREATE TABLE snapshots (
  snapshot_id     INTEGER PRIMARY KEY,
  node_id         TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  fetched_at      TEXT NOT NULL,
  last_checked_at TEXT NOT NULL,
  via             TEXT NOT NULL,                -- checked in code
  http_status     INTEGER,
  final_url       TEXT,
  redirects_json  TEXT NOT NULL DEFAULT '[]',
  mime            TEXT,
  etag            TEXT,
  last_modified   TEXT,
  content_hash    TEXT,
  word_count      INTEGER NOT NULL DEFAULT 0,
  complete        INTEGER NOT NULL CHECK (complete IN (0,1)),
  warnings_json   TEXT NOT NULL DEFAULT '[]',
  new_term_share  REAL,
  body_markdown   TEXT NOT NULL DEFAULT ''      -- extracted text, so notes can be rebuilt
);
CREATE INDEX idx_snapshots_node ON snapshots(node_id, fetched_at);

CREATE TABLE links (
  link_id       INTEGER PRIMARY KEY,
  src_id        TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  dst_id        TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  kind          TEXT NOT NULL CHECK (kind IN ('links_to','contains')),
  anchor        TEXT NOT NULL DEFAULT '',
  section       TEXT NOT NULL DEFAULT '',
  context       TEXT NOT NULL DEFAULT '',
  locator       TEXT NOT NULL DEFAULT '',
  position      TEXT NOT NULL CHECK (position IN ('body','list','nav','aside','footer','data')),
  occurrences   INTEGER NOT NULL DEFAULT 1,
  nofollow      INTEGER NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  closed_at     TEXT,
  first_snapshot_id INTEGER NOT NULL REFERENCES snapshots(snapshot_id),
  last_snapshot_id  INTEGER NOT NULL REFERENCES snapshots(snapshot_id)
);
CREATE UNIQUE INDEX idx_links_open ON links(src_id, dst_id, kind) WHERE closed_at IS NULL;
CREATE INDEX idx_links_dst ON links(dst_id) WHERE closed_at IS NULL;

CREATE TABLE page_terms (
  node_id  TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  term     TEXT NOT NULL,
  tf       INTEGER NOT NULL,
  in_title INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (node_id, term)
) WITHOUT ROWID;
CREATE INDEX idx_page_terms_term ON page_terms(term);

CREATE TABLE goals (
  goal_id    INTEGER PRIMARY KEY,
  text       TEXT NOT NULL,
  terms_json TEXT NOT NULL,
  active     INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE assessments (
  assessment_id  INTEGER PRIMARY KEY,
  goal_id        INTEGER REFERENCES goals(goal_id),
  verdict        TEXT NOT NULL CHECK (verdict IN ('suggest','enough')),
  reason_code    TEXT NOT NULL,
  inputs_json    TEXT NOT NULL,
  judgement_json TEXT,
  created_at     TEXT NOT NULL
);
CREATE TABLE suggestions (
  suggestion_id INTEGER PRIMARY KEY,
  assessment_id INTEGER NOT NULL REFERENCES assessments(assessment_id) ON DELETE CASCADE,
  node_id       TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  rank          INTEGER NOT NULL,
  score         REAL NOT NULL,
  parts_json    TEXT NOT NULL,
  reasons_json  TEXT NOT NULL,
  rating        INTEGER CHECK (rating BETWEEN 0 AND 5),
  decision      TEXT NOT NULL DEFAULT 'pending' CHECK (decision IN ('pending','approved','dismissed')),
  decided_at    TEXT,
  UNIQUE (assessment_id, node_id)
);

CREATE TABLE hosts (
  origin            TEXT PRIMARY KEY,
  robots_body       TEXT,
  robots_state      TEXT CHECK (robots_state IN ('ok','none','unreachable')),
  robots_fetched_at TEXT,
  next_allowed_at   TEXT
);

CREATE TABLE owned_files (
  rel_path     TEXT PRIMARY KEY,
  node_id      TEXT REFERENCES nodes(node_id) ON DELETE SET NULL,
  written_hash TEXT NOT NULL,
  written_at   TEXT NOT NULL
);
