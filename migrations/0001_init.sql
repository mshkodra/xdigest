CREATE TABLE accounts (
  user_id         TEXT PRIMARY KEY,
  handle          TEXT NOT NULL UNIQUE,
  display_name    TEXT,
  tier            TEXT NOT NULL CHECK (tier IN ('core','probation','grok','bench')),
  per_run_cap     INTEGER NOT NULL DEFAULT 10,
  since_id        TEXT,
  source          TEXT NOT NULL CHECK (source IN ('seed','manual','candidate','missed')),
  added_at        TEXT NOT NULL,
  tier_changed_at TEXT NOT NULL,
  bench_reason    TEXT
);

CREATE TABLE posts (
  post_id         TEXT PRIMARY KEY,
  author_id       TEXT NOT NULL REFERENCES accounts(user_id),
  created_at      TEXT NOT NULL,
  text            TEXT NOT NULL,
  lang            TEXT,
  conversation_id TEXT,
  is_quote        INTEGER NOT NULL DEFAULT 0,
  urls            TEXT NOT NULL DEFAULT '[]',   -- JSON array of expanded URLs
  mentions        TEXT NOT NULL DEFAULT '[]',   -- JSON array of handles
  metrics         TEXT,                         -- JSON public metrics
  lane            TEXT NOT NULL CHECK (lane IN ('api','grok','thread','miss')),
  run_id          INTEGER REFERENCES runs(run_id),
  fetched_at      TEXT NOT NULL
);

CREATE TABLE scores (
  post_id     TEXT PRIMARY KEY REFERENCES posts(post_id),
  relevance   INTEGER NOT NULL CHECK (relevance BETWEEN 0 AND 10),
  category    TEXT NOT NULL,
  story_key   TEXT NOT NULL,
  primary_url TEXT,
  reason      TEXT,
  model       TEXT NOT NULL,
  scored_at   TEXT NOT NULL
);

CREATE TABLE stories (
  story_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  story_key     TEXT NOT NULL UNIQUE,
  title         TEXT,
  primary_url   TEXT,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL
);

CREATE TABLE story_posts (
  story_id INTEGER NOT NULL REFERENCES stories(story_id),
  post_id  TEXT NOT NULL REFERENCES posts(post_id),
  PRIMARY KEY (story_id, post_id)
);

CREATE TABLE digests (
  digest_id         INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id            INTEGER NOT NULL REFERENCES runs(run_id),
  sent_at           TEXT,
  header_message_id TEXT,
  posts_read        INTEGER NOT NULL DEFAULT 0,
  posts_filtered    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE digest_items (
  item_id      INTEGER PRIMARY KEY AUTOINCREMENT,
  digest_id    INTEGER NOT NULL REFERENCES digests(digest_id),
  story_id     INTEGER NOT NULL REFERENCES stories(story_id),
  section      TEXT NOT NULL CHECK (section IN ('important','medium','low')),
  rank         INTEGER NOT NULL,
  score        REAL NOT NULL,
  outside_list INTEGER NOT NULL DEFAULT 0,
  message_id   TEXT,          -- Important and Medium items; Low items share one message
  body         TEXT NOT NULL
);

CREATE TABLE feedback (
  feedback_id INTEGER PRIMARY KEY AUTOINCREMENT,
  item_id     INTEGER NOT NULL REFERENCES digest_items(item_id),
  value       INTEGER NOT NULL CHECK (value IN (-1, 1)),
  created_at  TEXT NOT NULL,
  UNIQUE (item_id)           -- one row per item; mirrors the current reaction state
);

CREATE TABLE account_refs (   -- who on the list points at whom off the list
  referrer_id   TEXT NOT NULL REFERENCES accounts(user_id),
  target_handle TEXT NOT NULL,
  post_id       TEXT NOT NULL REFERENCES posts(post_id),
  kind          TEXT NOT NULL CHECK (kind IN ('mention','quote')),
  created_at    TEXT NOT NULL,
  PRIMARY KEY (post_id, target_handle, kind)
);

CREATE TABLE candidates (
  handle            TEXT PRIMARY KEY,
  first_seen_at     TEXT NOT NULL,
  sources           TEXT NOT NULL DEFAULT '[]',  -- JSON: 'refs','sweep','missed'
  status            TEXT NOT NULL CHECK (status IN ('new','proposed','approved','rejected')),
  last_proposed_at  TEXT
);

CREATE TABLE review_proposals (
  proposal_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at      TEXT NOT NULL,
  action          TEXT NOT NULL CHECK (action IN ('add','bench','move_to_grok','promote')),
  handle          TEXT NOT NULL,
  replaces_handle TEXT,        -- set when the list is full: approving benches this one too
  evidence        TEXT NOT NULL,
  message_id      TEXT,
  status          TEXT NOT NULL CHECK (status IN ('pending','approved','rejected','expired')),
  decided_at      TEXT
);

CREATE TABLE misses (
  miss_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  url         TEXT NOT NULL,
  reported_at TEXT NOT NULL,
  diagnosis   TEXT CHECK (diagnosis IN
              ('author_not_tracked','scored_low','cut_by_cap','not_fetched','unknown')),
  post_id     TEXT,
  notes       TEXT
);

CREATE TABLE spend_ledger (
  entry_id  INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        TEXT NOT NULL,
  run_id    INTEGER REFERENCES runs(run_id),
  provider  TEXT NOT NULL CHECK (provider IN ('x','xai','llm')),
  kind      TEXT NOT NULL,   -- e.g. post_read, user_read, x_search_call, tokens_in
  units     REAL NOT NULL,
  unit_cost REAL NOT NULL,
  cost_usd  REAL NOT NULL,
  meta      TEXT
);

CREATE TABLE runs (
  run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
  kind          TEXT NOT NULL,        -- run, inbox, review
  started_at    TEXT NOT NULL,
  finished_at   TEXT,
  status        TEXT NOT NULL CHECK (status IN ('running','ok','failed')),
  last_step     TEXT,
  error_cause   TEXT,
  error_fix     TEXT,
  degrade_level INTEGER NOT NULL DEFAULT 0,
  stats         TEXT                  -- JSON counters
);

CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);  -- e.g. last processed Discord message id
