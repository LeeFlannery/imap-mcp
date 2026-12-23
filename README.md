# imap-mcp

[![Latest release](https://img.shields.io/github/v/release/LeeFlannery/imap-mcp?sort=semver)](https://github.com/LeeFlannery/imap-mcp/releases/latest)
[![CI](https://github.com/LeeFlannery/imap-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/LeeFlannery/imap-mcp/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

All your mailboxes, one MCP server, read-only.

Point it at any number of IMAP accounts (Gmail, Fastmail, iCloud, Migadu,
self-hosted, anything that speaks IMAP) and your MCP client can list, search,
and read across every one of them in a single call. Ask "what's unread across
all my accounts?" or "find the invoice from Hetzner" and get answers that span
providers, not one inbox at a time.

**Strictly read-only.** No send, no delete, no flag changes, no folder moves.
Every folder is opened with `EXAMINE` (read-only select), so the server itself
refuses changes, and every fetch uses `BODY.PEEK`, so reading a message never
marks it as read. Your mailboxes look exactly the same after a session as
before it.

**No secrets on disk.** The config file names an environment variable per
account; passwords only ever exist in the server process environment. Bring
your own secret manager, or just export a variable.

## Things to ask it

Once it's registered, just talk to your client like you'd talk to someone who
can see your mail but isn't allowed to touch it:

- "What's unread across all my accounts since Monday?"
- "Find the Hetzner invoice from July and tell me the total."
- "Did I ever answer Sam about the lease?" (it searches Sent too)
- "Which newsletters showed up this week, and which can I skip?"

It reads, it summarizes, it finds. It will never archive, delete, reply, or
quietly mark something as read behind your back.

## Why IMAP

Assistant mail integrations usually connect one Gmail or one Outlook account.
IMAP is the protocol nearly every provider already speaks, so one small server
covers your whole mail footprint with a single read-only code path, no OAuth
apps to register, and nothing granted write access.

## Quickstart

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/LeeFlannery/imap-mcp
cd imap-mcp
cp accounts.example.toml accounts.toml
$EDITOR accounts.toml           # add your accounts
export PERSONAL_IMAP_PASSWORD='...'
uv run imap-mcp                 # starts the MCP server on stdio
```

That's it. Register it with your MCP client (below) and start asking about
your mail.

## Configure accounts

`accounts.toml` is gitignored and holds no secrets:

```toml
[[account]]
key = "personal"                        # short id used in tool calls
label = "you@example.com (Fastmail)"    # optional, defaults to email
email = "you@example.com"               # IMAP login
host = "imap.fastmail.com"
port = 993                              # optional, defaults to 993
password_env = "PERSONAL_IMAP_PASSWORD" # env var holding the password
enabled = true                          # optional, defaults to true
```

Add one `[[account]]` block per mailbox. `enabled = false` keeps an account
listed but never logs into it. Set `IMAP_MCP_ACCOUNTS=/path/to/accounts.toml`
to keep the config outside the repo.

### Provider cheat sheet

| Provider | Host | Password |
|----------|------|----------|
| Gmail / Google Workspace | `imap.gmail.com` | [App password](https://myaccount.google.com/apppasswords) (requires 2FA; the spaces Google shows are stripped automatically) |
| Fastmail | `imap.fastmail.com` | [App password](https://www.fastmail.help/hc/en-us/articles/360058752854) |
| iCloud | `imap.mail.me.com` | [App-specific password](https://support.apple.com/102654) |
| Yahoo | `imap.mail.yahoo.com` | [App password](https://help.yahoo.com/kb/SLN15241.html) |
| Migadu | `imap.migadu.com` | Mailbox password |
| Outlook.com / Microsoft 365 | not supported | Microsoft has retired IMAP basic auth; OAuth is not implemented here |

All standard providers use port 993 (implicit TLS), the default.

### Passwords

Each account's `password_env` names an environment variable that must be set
when the server runs. Any of these work:

```sh
# plain export in the shell that launches your MCP client
export PERSONAL_IMAP_PASSWORD='...'

# direnv, sops, pass, whatever you already use

# 1Password: put op:// references in an env file and wrap the command
op run --env-file=op.env -- uv run imap-mcp
```

## Register with an MCP client

### Claude Code

```sh
claude mcp add imap -- uv run --directory /path/to/imap-mcp imap-mcp
```

Or in `.mcp.json` / your user MCP config:

```json
{
  "mcpServers": {
    "imap": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/imap-mcp", "imap-mcp"]
    }
  }
}
```

### Claude Desktop and other clients

Same command and args in the client's MCP server config
(`claude_desktop_config.json`, etc.). Any stdio MCP client works.

Either way, the password env vars must be visible to the spawned process:
export them in the environment the client launches from, or wrap the command
in your secret injector, e.g. `"command": "op"`,
`"args": ["run", "--env-file=/path/to/op.env", "--", "uv", "run", ...]`.

## Versions and releases

Every release is a git tag with a [GitHub Release](https://github.com/LeeFlannery/imap-mcp/releases) page:
what changed, who to thank, and a wheel if you want one. The whole story,
release by release, is in [CHANGELOG.md](CHANGELOG.md).

Version numbers follow [semver](https://semver.org) with the usual 0.x rule:
until 1.0, a **minor** bump (0.2.0 to 0.3.0) may change a tool's arguments or
output, and a **patch** bump (0.2.0 to 0.2.1) only fixes bugs. Before you jump
a minor version, read that release's **Breaking** heading. It's short, and it
will save you a confused afternoon.

### Run a specific version

No clone needed. [uvx](https://docs.astral.sh/uv/guides/tools/) installs a
tagged release into a cached, throwaway environment and runs it:

```sh
uvx --from git+https://github.com/LeeFlannery/imap-mcp@v0.2.1 imap-mcp
```

Run this way, the server has no project folder to find `accounts.toml` in,
so it reads `~/.config/imap-mcp/accounts.toml` (or
`$XDG_CONFIG_HOME/imap-mcp/accounts.toml`). Keep your config there, or point
`IMAP_MCP_ACCOUNTS` at its absolute path as below. The password variables
still need to be set, exactly as above.

Pinned in Claude Code:

```sh
claude mcp add --env IMAP_MCP_ACCOUNTS=/Users/you/.config/imap-mcp/accounts.toml \
  imap -- uvx --from git+https://github.com/LeeFlannery/imap-mcp@v0.2.1 imap-mcp
```

Or in any client's JSON config:

```json
{
  "mcpServers": {
    "imap": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/LeeFlannery/imap-mcp@v0.2.1", "imap-mcp"],
      "env": {"IMAP_MCP_ACCOUNTS": "/Users/you/.config/imap-mcp/accounts.toml"}
    }
  }
}
```

To upgrade, change the tag (the badge at the top shows the newest), skim the
changelog, restart your client. To go back, change it back. Nothing is stored
anywhere except your own config file, so switching versions is free. Want the
bleeding edge instead? Use `@main`, and enjoy.

## Tools

**`list_accounts()`** configured accounts with live status. Run this first;
it tells you which mailboxes are queryable and what to pass as `account`.

```json
{"account": "personal", "email": "you@example.com", "enabled": true, "status": "ok"}
```

**`list_folders(account)`** the selectable folders of one account (INBOX,
Sent, Archive, ...). Use the names as `folder` in the other tools.

**`list_emails(account?, folder?, since?, unread_only?, limit?)`** recent mail
in one folder (default `INBOX`), newest first. Omit `account` to merge all
enabled accounts into one timeline.

**`search_emails(query, account?, folder?, since?, limit?)`** free-text search
over sender, subject, and body. Searches every folder unless you name one, and
every account unless you name one. On accounts with an "all mail" folder
(Gmail's All Mail, or any folder flagged `\All`), that folder alone is
searched: it already holds everything except spam and trash, including
archived mail that is in no other folder. Elsewhere the all-folders search
skips spam, trash and virtual folders that repeat mail from elsewhere
(Starred, Important), by their special-use flags and, for servers without those flags,
by a last path segment named Trash, Spam, Junk, Junk Email, Deleted Items, ...
(so `Clients/Spam` is skipped too). It drops duplicates by Message-ID, keeping
the INBOX copy.

Both return compact rows:

```json
{"account": "personal", "folder": "INBOX", "id": "4711",
 "message_id": "<20260703091244.1234@hetzner.com>", "from": "billing@hetzner.com",
 "to": ["you@example.com"], "subject": "Invoice 2026-07",
 "date": "2026-07-03T09:12:44+00:00", "unread": true, "snippet": "Your invoice for July...",
 "has_attachments": true, "attachments_truncated": false,
 "attachments": [{"index": 0, "filename": "invoice.pdf", "content_type": "application/pdf",
                  "encoded_size": 48213}]}
```

Listing never downloads a whole message. Rows start from headers only; then
the server's BODYSTRUCTURE (one metadata request per folder for every 50 rows)
gives `has_attachments`, `attachments` and the message's text part, and the
`snippet` comes from the first few KB of that part alone (4 KB of plain text,
or 32 KB of HTML, converted to its visible text). None of this marks anything
read, and no attachment is transferred. Each attachment's `index` is the one `get_email` and `save_attachment`
use for that message. `encoded_size` is the size on the wire in bytes; base64
makes it about a third larger than the file `get_email` reports in `size`.
Inline images without a file name (signature logos, pictures in the body) are
not listed. At most 20 are listed per row; `attachments_truncated` is `true`
when there were more. If the structure can't be read for a message,
`has_attachments` is `null` and `attachments` is empty: unknown, not "none",
and its `snippet` is empty.
Error rows have no attachment fields.

**`get_email(account, id, folder)`** one full message by the `id` and
`folder` from the same row. Both are required: IMAP UIDs are per folder, so an
id from one folder means a different message in another. Plain-text body is
preferred; HTML-only mail comes back as its visible text, with paragraphs on
their own lines and link targets in brackets. Scripts, styles and text hidden
with common inline styles (`display:none` and the like) are dropped. Other
tricks, such as white-on-white or 1px text, are not detected, so treat the
body as untrusted input either way. Plus an `attachments` list
(index, filename, content type, size). Reading it does not mark it read.

**`save_attachment(account, id, index, folder)`** saves one attachment (by its
`index` from `get_email`, with the same `id` and `folder`) into
`IMAP_MCP_ATTACHMENT_DIR` (an absolute path; `~` is expanded) and returns the
file path, so the client can read it with its own file tools (PDFs, images,
...). Disabled unless that variable is set. Attachments larger than
`IMAP_MCP_ATTACHMENT_MAX_MB` (default 25) are refused and nothing is written. Files land only in that directory, with a
cleaned name prefixed by account, folder, id and index, joined with `~` (a
folder or account name that had to be shortened or cleaned also gets a short
hash, so two attachments never share a file name); nothing is opened or
executed.

Dates are ISO (`YYYY-MM-DD`); `since` filters everywhere; `limit` applies per
account when merging, from 1 to 200 (larger values are capped). If one account or folder is down, its error comes back
as a row and the others still answer. A server that stops answering fails
after `IMAP_MCP_TIMEOUT` seconds (default 30) instead of hanging the call;
the limit applies to connecting and to each read.

## Audit log

Set `IMAP_MCP_AUDIT_LOG` to a file path, e.g. `~/imap-mcp-audit.log`, to get
one JSON line per mail tool call, failed calls included: time, tool, arguments
(including search queries), and the messages returned (account, folder, id,
sender, subject, date; for saved attachments the file name and path) or the
error. Bodies, snippets and attachment contents are never logged.
`~` is expanded; a relative path resolves against the server's working
directory, which depends on the MCP client. The file is created readable by
its owner only (mode 0600 on POSIX). Unset, nothing is written.

## Troubleshooting

- **`status: "no-credential"`**: the account's `password_env` variable is not
  set in the server's environment. Remember the server inherits its env from
  whatever launched it (your MCP client), not from your interactive shell.
- **`status: "unreachable: MailboxLoginError"`** on Gmail/iCloud/Yahoo: you're
  using the account password; these providers require an app password (see
  cheat sheet).
- **`status: "unreachable: SSLCertVerificationError"`**: the mail server's
  certificate is not trusted, has expired, or is for another host name. Check
  `host` first. For a self-hosted server with its own certificate, set
  `SSL_CERT_FILE` in the server's environment to a PEM file that holds it (plus
  the usual public certificates, if you also have accounts elsewhere). If every
  account fails on macOS with Python from python.org, run its
  `Install Certificates.command` once.
- **Config not found**: the server reads `IMAP_MCP_ACCOUNTS` if it is set;
  otherwise `accounts.toml` next to `pyproject.toml` when run from a clone,
  then `~/.config/imap-mcp/accounts.toml`. The error names every path it
  tried. Set `IMAP_MCP_ACCOUNTS` to an absolute path to skip the guessing.
- **`TimeoutError` on a slow server**: the server took longer than
  `IMAP_MCP_TIMEOUT` seconds (default 30) to answer. Raise it, for example
  `IMAP_MCP_TIMEOUT=90`.

## Development

```sh
uv run pytest
```

No network needed: the IMAP layer is faked. The suite locks in the
read-only contract (read-only select and `mark_seen=False` on every fetch),
per-account and per-folder error isolation, the audit log, and config
handling.

See [CONTRIBUTING.md](CONTRIBUTING.md) for how changes get into `main`, and
[SECURITY.md](SECURITY.md) to report a vulnerability privately.

## Contributors

Thanks to the people who have made imap-mcp better:

- [Matthijs (@empewoow)](https://github.com/empewoow): searching every
  folder, read-only folder access and the opt-in audit log
  ([#3](https://github.com/LeeFlannery/imap-mcp/pull/3)), and listing and
  saving attachments ([#4](https://github.com/LeeFlannery/imap-mcp/pull/4)).
- [Guillermo B (@kikenandez)](https://github.com/kikenandez): attachment
  metadata on `list_emails` and `search_emails` rows
  ([#5](https://github.com/LeeFlannery/imap-mcp/pull/5)).

## License

MIT
