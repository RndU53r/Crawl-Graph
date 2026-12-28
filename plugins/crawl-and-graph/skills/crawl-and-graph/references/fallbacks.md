# When a page needs help

Each item in `needs_help` has a `help` value. Tool names differ between Claude surfaces, so use
whatever browser or web fetch tool this session has.

| `help` | What to do |
|---|---|
| `login` | Ask the user to confirm the site and that they are signed in there. Read the page in their browser. Collect the text, and the links separately, because page text leaves out link addresses. Write a payload with `via: browser` and `access: private`, then run `ingest --file <path>` |
| `browser` | The page only renders in a browser. Same as `login`, without asking about signing in |
| `network` | Read the page with the web fetch tool and `ingest` it with `via: ingest` and `links_complete: false`. Tell the user that adding the site to the allowed list avoids this |
| `upload` | Ask the user to upload the file, or a ZIP of the folder |

Never work around a CAPTCHA, a paywall, robots rules or a site's refusal. A page that comes
back `blocked` stays unread unless the user reads it and gives it to you. Ask before working
around a network block.

## Payload for `ingest`

```json
{
  "url": "https://example.com/account/guide",
  "title": "Guide",
  "content": "the page text, as Markdown or plain text",
  "content_type": "text/markdown",
  "links": [{"url": "https://example.com/next", "anchor": "Next step"}],
  "links_complete": false,
  "access": "private",
  "via": "browser"
}
```

`content_type` is `text/html`, `text/markdown`, `text/plain` or `application/json`. Set
`links_complete` to `true` only if every link on the page was collected. No other fields are
accepted. Do not put cookies, tokens or passwords anywhere in the payload.
