-- What a post quotes or replies to, as the X API reports it: [{"type": "quoted", "id": "..."}].
-- Lets the context step fetch the post being answered, so commentary is written up as such.
ALTER TABLE posts ADD COLUMN refs TEXT NOT NULL DEFAULT '[]';
