# The webhook body

```json
{
  "v": 1,
  "id": "n-0a1b2c3d4e5f",
  "kind": "permission",
  "title": "alice-api needs permission",
  "text": "web/api",
  "ref": "box1/claude-0a1b2c3d4e5f",
  "host": "box1",
  "link": "https://agents.example.com/app/agents/box1/claude-0a1b2c3d4e5f",
  "since": "2030-01-01T12:00:00+00:00",
  "ts": "2030-01-01T12:00:05+00:00"
}
```

`ref`, `host`, `link` and `since` are there only when known. With `include_screen` there is also
`screen`, or `screen_error` (a code) when the screen could not be read.
