# The imap-mcp demo

A page where anyone can run imap-mcp's tools against made-up mailboxes, and
check its read-only promise on a real mail server. No AI model is involved: a
visitor picks the tool calls.

One container runs two programs:

- **Dovecot**, a real IMAP server, holding the mail in `mailbox.py`. It listens
  inside the container only. The mail, the password and the certificate are
  made again at every start.
- **`app.py`**, which serves imap-mcp's own tools at `/mcp`, the page, the live
  checks in `checks.py`, and `/health`. The page calls `/mcp` from the
  browser, so the messages it shows are the real ones.

`accounts.demo.toml` also lists an account whose server is always down, to show
that the others still answer.

## Run it locally

From the repository root:

```sh
docker build -f demo/Dockerfile -t imap-mcp-demo .
docker run --rm -p 10000:10000 imap-mcp-demo
```

Then open <http://localhost:10000>.

## Run it on Render

`render.yaml` describes one Docker web service on the smallest paid instance
($7 a month in December 2026). To run it at no cost, change `plan` to `free`:
the service then sleeps after 15 idle minutes and takes about a minute to wake.

In the Render dashboard choose **New > Blueprint** and pick this repository. No
secrets are needed. For a custom domain, set `DEMO_HOSTS` to its host name;
`/mcp` refuses other names.

Each visitor is limited to a burst of 30 requests, then one a second.
