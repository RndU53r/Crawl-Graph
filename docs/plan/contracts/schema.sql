-- link-graph store, schema version 1. Source of truth; Markdown, graph.json and graph.html are rebuilt from it.
-- Times are UTC ISO-8601 text ("2026-12-28T10:00:00Z"). Booleans are 0/1.
PRAGMA foreign_keys = ON;

CREATE TABLE meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
INSERT INTO meta VALUES ('schema_version', '1');

-- A place content is read from. root_ref is the origin, folder path or repo URL.
CREATE TABLE sources (
  source_id   TEXT PRIMARY KEY,                 -- s_ + sha256(kind|root_ref)[:16]
  kind        TEXT NOT NULL CHECK (kind IN ('web','folder','repo')),
  root_ref    TEXT NOT NULL,
  version_ref TEXT,                             -- commit SHA for repo, else NULL
  config_json TEXT NOT NULL DEFAULT '{}',
  created_at  TEXT NOT NULL,
  UNIQUE (kind, root_ref)
);

-- One row per page, file or repo, whether read yet or only seen as a link target.
CREATE TABLE nodes (
  node_id       TEXT PRIMARY KEY,               -- n_ + sha256(node_key)[:16]
  node_key      TEXT NOT NULL UNIQUE,           -- normalized URL, or file:<source_id>/<relpath>, or repo:<url>
  source_id     TEXT NOT NULL REFERENCES sources(source_id),
  kind          TEXT NOT NULL CHECK (kind IN ('page','pdf','json','file','repo','other')),
  fetch_ref     TEXT NOT NULL,                  -- the URL or path exactly as first seen; used to fetch
  title         TEXT,
  description   TEXT,
  status        TEXT NOT NULL CHECK (status IN
                ('discovered','approved','fetching','fetched','failed','blocked','needs_login','skipped','dismissed')),
  status_reason TEXT,                           -- machine code, see LOW_LEVEL_DESIGN.md section 5
  origin        TEXT NOT NULL CHECK (origin IN ('user','link','container')),
  access        TEXT NOT NULL DEFAULT 'public' CHECK (access IN ('public','private')),
  depth         INTEGER NOT NULL DEFAULT 0,     -- link distance from the nearest user-given input
  note_path     TEXT UNIQUE,                    -- set once, never renamed
  current_snapshot_id INTEGER,
  attempts      INTEGER NOT NULL DEFAULT 0,
  lease_until   TEXT,                           -- set while status = 'fetching'
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE INDEX idx_nodes_status ON nodes(status);
CREATE INDEX idx_nodes_source ON nodes(source_id);

-- Other keys that mean the same node: redirects, rel=canonical, repo blob URLs.
CREATE TABLE aliases (
  alias_key  TEXT PRIMARY KEY,
  node_id    TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  reason     TEXT NOT NULL CHECK (reason IN ('redirect','canonical','repo_blob','user')),
  created_at TEXT NOT NULL
);

-- One row per fetch attempt that returned a response, including failures.
CREATE TABLE snapshots (
  snapshot_id     INTEGER PRIMARY KEY,
  node_id         TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  fetched_at      TEXT NOT NULL,
  last_checked_at TEXT NOT NULL,                -- moved forward by a 304 or an equal hash
  via             TEXT NOT NULL CHECK (via IN ('http','file','git','ingest','browser')),
  http_status     INTEGER,
  final_url       TEXT,
  redirects_json  TEXT NOT NULL DEFAULT '[]',
  mime            TEXT,
  etag            TEXT,
  last_modified   TEXT,
  content_hash    TEXT,                         -- sha256 of extracted Markdown body; NULL on failure
  word_count      INTEGER NOT NULL DEFAULT 0,
  complete        INTEGER NOT NULL CHECK (complete IN (0,1)),  -- only complete snapshots may close links
  warnings_json   TEXT NOT NULL DEFAULT '[]',
  new_term_share  REAL                          -- novelty of this page when first read, 0..1
);
CREATE INDEX idx_snapshots_node ON snapshots(node_id, fetched_at);

-- One row per interval in which a source page linked to a target. Closed, never deleted.
CREATE TABLE links (
  link_id       INTEGER PRIMARY KEY,
  src_id        TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  dst_id        TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  kind          TEXT NOT NULL CHECK (kind IN ('links_to','contains')),
  anchor        TEXT NOT NULL DEFAULT '',       -- best anchor text, max 200 chars
  section       TEXT NOT NULL DEFAULT '',       -- nearest heading
  context       TEXT NOT NULL DEFAULT '',       -- surrounding sentence, max 300 chars
  locator       TEXT NOT NULL DEFAULT '',       -- "p. 4" for PDF, "items[3].url" for JSON
  position      TEXT NOT NULL CHECK (position IN ('body','list','nav','aside','footer','data')),
  occurrences   INTEGER NOT NULL DEFAULT 1,
  nofollow      INTEGER NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  closed_at     TEXT,                           -- when we noticed it was gone; true removal lies in (last_seen_at, closed_at]
  first_snapshot_id INTEGER NOT NULL REFERENCES snapshots(snapshot_id),
  last_snapshot_id  INTEGER NOT NULL REFERENCES snapshots(snapshot_id)
);
CREATE UNIQUE INDEX idx_links_open ON links(src_id, dst_id, kind) WHERE closed_at IS NULL;
CREATE INDEX idx_links_dst ON links(dst_id) WHERE closed_at IS NULL;

-- Term counts of the current snapshot body, with link text removed. Drives coverage and novelty.
CREATE TABLE page_terms (
  node_id  TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
  term     TEXT NOT NULL,
  tf       INTEGER NOT NULL,
  in_title INTEGER NOT NULL DEFAULT 0,          -- appears in title or a heading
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

-- One row per "should we crawl further?" answer.
CREATE TABLE assessments (
  assessment_id  INTEGER PRIMARY KEY,
  goal_id        INTEGER REFERENCES goals(goal_id),
  verdict        TEXT NOT NULL CHECK (verdict IN ('suggest','enough')),
  reason_code    TEXT NOT NULL,
  inputs_json    TEXT NOT NULL,                 -- coverage, mean gain, best score, page count, weights
  judgement_json TEXT,                          -- validated answer from the host model, if any
  created_at     TEXT NOT NULL
);
CREATE TABLE suggestions (
  suggestion_id INTEGER PRIMARY KEY,            -- shown to the user as "S12"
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

-- Per host politeness state and robots cache.
CREATE TABLE hosts (
  origin           TEXT PRIMARY KEY,            -- scheme://host:port
  robots_body      TEXT,
  robots_state     TEXT CHECK (robots_state IN ('ok','none','unreachable')),
  robots_fetched_at TEXT,
  next_allowed_at  TEXT
);

-- Files this tool created, so it never overwrites or deletes anything else.
CREATE TABLE owned_files (
  rel_path     TEXT PRIMARY KEY,
  node_id      TEXT REFERENCES nodes(node_id) ON DELETE SET NULL,
  written_hash TEXT NOT NULL,                   -- hash of the generated block as last written
  written_at   TEXT NOT NULL
);

CREATE VIRTUAL TABLE notes_fts USING fts5(node_id UNINDEXED, title, body);
