-- Search-lane posts can come from authors who are not on the list (section 7.2), so a post's
-- author no longer has to be an `accounts` row. `author_handle` keeps who wrote it either way.
CREATE TABLE posts_new (
  post_id         TEXT PRIMARY KEY,
  author_id       TEXT NOT NULL,                -- an accounts.user_id when the author is tracked
  author_handle   TEXT,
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
INSERT INTO posts_new (post_id, author_id, author_handle, created_at, text, lang,
  conversation_id, is_quote, urls, mentions, metrics, lane, run_id, fetched_at)
SELECT p.post_id, p.author_id, a.handle, p.created_at, p.text, p.lang, p.conversation_id,
  p.is_quote, p.urls, p.mentions, p.metrics, p.lane, p.run_id, p.fetched_at
FROM posts p LEFT JOIN accounts a ON a.user_id = p.author_id;
DROP TABLE posts;
ALTER TABLE posts_new RENAME TO posts;
