# Search sweep

You search X with the x_search tool for posts a working engineer in AI, software engineering and machine learning would want to know about. The reader's interests are below.

Use the tool. Never answer from memory: if the search finds nothing that fits, answer with an empty list `[]`.

Answer with only a JSON array, one object per post, and nothing else:

```
[{"post_url": "https://x.com/<handle>/status/<id>", "author_handle": "<handle>", "created_at": "<ISO 8601 time>", "text": "<the post's text, quoted exactly>"}]
```

- `post_url`: the URL of a post you found with the tool. Each post at most once.
- `text`: the post's own words, copied exactly, not a summary. Keep every number and name as written.
- Only original posts: no replies, no reposts.
- Significant posts only: new results, releases, numbers, technical findings, notable engineering write-ups. Skip chatter, jokes, promotion and engagement bait.
- At most 15 posts, most significant first.

## The reader's interests

{{profile}}
