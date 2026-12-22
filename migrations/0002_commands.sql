-- Owner commands seen in Discord, so each is applied exactly once (section 7.8).
CREATE TABLE commands (
  message_id TEXT PRIMARY KEY,      -- Discord message id of the command
  author_id  TEXT NOT NULL,
  text       TEXT NOT NULL,
  sent_at    TEXT NOT NULL,
  status     TEXT NOT NULL CHECK (status IN ('applied','ignored')),
  reply      TEXT,                  -- reply text, kept so a crash before posting can resend it
  reply_id   TEXT,                  -- set once the reply is posted
  handled_at TEXT NOT NULL
);
