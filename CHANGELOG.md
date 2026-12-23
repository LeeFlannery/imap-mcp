# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
While the version is below 1.0.0, a minor release (0.x.0) may break a tool's
arguments or output, and a patch release (0.x.y) only fixes bugs. Breaking
changes are listed under **Breaking**.

## [Unreleased]

## [0.2.2] - 2026-12-22

### Changed

- `imap-tools` is now required as `>=1.17.2`. Earlier versions took much longer
  to read a message the more headers it had, so a crafted one could slow a
  call down. ([#22])

### Security

- The mail server's TLS certificate and host name are now verified before the
  password is sent. Earlier versions accepted any certificate, so someone able
  to intercept the connection could read the password and mail. A server with
  a self-signed or private certificate now shows as
  `unreachable: SSLCertVerificationError` until you trust it; see
  Troubleshooting in the README. ([#24])

## [0.2.1] - 2026-12-22

### Fixed

- Listing and searching no longer download whole messages. Snippets were
  built from full message downloads, attachments included, so a `list_emails`
  on an inbox of large PDFs pulled every one of them into memory. Rows now
  start from headers only, and the snippet comes from the first 4 KB of the
  message's text part (32 KB for HTML), found through `BODYSTRUCTURE`. A
  message whose structure can't be read gets an empty snippet. ([#20])
- HTML-only mail was returned as raw HTML in `get_email`'s `body` and in
  snippets. It is now converted to text. Scripts, styles and text hidden with
  common inline styles such as `display:none` are dropped, so the usual ways
  to hide text from a person no longer reach the model. This is a filter, not
  a guarantee: white-on-white or 1px text, for example, still comes through.
  ([#20])
- A mail server that stopped answering hung the tool call, and with it every
  multi-account call and `list_accounts`. Connections now time out after
  `IMAP_MCP_TIMEOUT` seconds (default 30), on connect and on each read.
  ([#20])
- `limit` on `list_emails` and `search_emails` had no bounds, and a negative
  value fetched nearly every message in the folder. It is now kept between 1
  and 200: larger values are capped and smaller ones become 1, without an
  error. ([#20])

### Added

- `SECURITY.md`: report vulnerabilities privately through GitHub. ([#20])

## [0.2.0] - 2026-12-12

### Breaking

- `get_email` now requires a `folder` argument, because IMAP UIDs are only
  unique within a folder. Pass the `folder` value from the `list_emails` or
  `search_emails` row. ([#3] by [@empewoow])
- `search_emails` without a `folder` now searches every folder (on Gmail, All
  Mail) instead of only INBOX, so the same call can return different rows.
  Each row's `id` is only valid with that row's `folder`. Pass
  `folder="INBOX"` to keep the old behavior. ([#3] by [@empewoow], [#7])
- `get_email` refuses a disabled account; 0.1.0 read it anyway. Enable the
  account in `accounts.toml` to read it. ([#3] by [@empewoow])
- `get_email` accepts only a single numeric IMAP UID as `id`. 0.1.0 passed the
  value to the server as is, so a range such as `1:*` returned the first
  match. Pass the `id` from a `list_emails` or `search_emails` row. ([#4] by [@empewoow])

### Added

- `list_folders` tool, and an optional `folder` argument on `list_emails`,
  `search_emails` and `get_email`. `search_emails` searches all folders by
  default; rows now include `folder`. ([#3] by [@empewoow])
- Opt-in audit log: set `IMAP_MCP_AUDIT_LOG` to append one JSON line per mail
  tool call, with metadata only and never message bodies. The file is created
  with mode 0600 and failed calls are recorded too. ([#3] by [@empewoow])
- Pushing a version tag publishes a GitHub Release, with notes taken from
  this file and the wheel and sdist attached. A test checks that the version
  in `pyproject.toml` always has a section here. ([#8])
- README: how to run a specific release with `uvx`, the version rules, and a
  few things to ask. ([#8])
- `get_email` returns an `attachments` list (index, filename, content type,
  size), and a new `save_attachment(account, id, index, folder)` tool writes
  one attachment into the opt-in `IMAP_MCP_ATTACHMENT_DIR` (an absolute path)
  and returns where it landed. Attachments over `IMAP_MCP_ATTACHMENT_MAX_MB`
  (default 25) are refused, and every save is audited. ([#4] by [@empewoow])
- `list_emails` and `search_emails` rows carry `has_attachments`,
  `attachments` (`index`, `filename`, `content_type`, `encoded_size`) and
  `attachments_truncated`, read from `BODYSTRUCTURE` in one extra metadata
  request per folder for every 50 rows. Each `index` matches `get_email` and
  `save_attachment`. ([#5] by [@kikenandez])

### Changed

- Folders are opened with `EXAMINE` (read-only select) instead of `SELECT`, so
  the server itself refuses changes, on top of `BODY.PEEK`. ([#3] by [@empewoow])
- The all-folders search skips Trash, Spam/Junk and virtual folders that
  repeat mail from elsewhere, drops duplicate Message-IDs (keeping the INBOX
  copy), and fetches bodies only for the rows it returns. ([#3] by [@empewoow])
- Rows sort on the real UTC time instead of the ISO date string, and folder
  flags are compared case-insensitively. ([#3] by [@empewoow])
- `list_folders` refuses disabled accounts, like `get_email` (see
  Breaking). ([#3] by [@empewoow])
- The server reports the version from the installed package, so
  `pyproject.toml` is the only place the version is set. ([#8])

### Fixed

- `save_attachment` no longer lets two attachments write to the same file.
  Folder (and account) names were shortened to 60 (and 40) characters and
  cleaned of unsafe characters, so two long folders that differ only near the
  end, or names like `a/b` and `a_b`, produced the same file name and the
  second save overwrote the first. A name that had to be shortened or cleaned
  now carries an 8-character hash of the original. The parts of the name were
  also joined with `-`, which names may contain, so folder `INBOX-1` and an
  attachment named `0-a.pdf` in `INBOX` could collide; the parts are now
  joined with `~`, as in `work~INBOX~42~0~a.pdf`. ([#12])
- `search_emails` with non-ASCII text, such as `café`, failed in every folder
  with a `UnicodeEncodeError`, because searches were always sent as US-ASCII.
  A query with non-ASCII text is now sent as UTF-8. ([#12])
- On Gmail, the default all-folders search found no archived mail,
  because archived mail lives only in All Mail, which was skipped. When an
  account has a `\All` folder, the search now uses that folder alone. ([#7])
- Installed with `uvx` or pip, the server looked for `accounts.toml` inside
  its own install folder, so without `IMAP_MCP_ACCOUNTS` every tool failed
  with a path in the uv cache. It now falls back to
  `~/.config/imap-mcp/accounts.toml` (or `$XDG_CONFIG_HOME/imap-mcp/`), expands
  `~` in `IMAP_MCP_ACCOUNTS`, and a missing config names every path it tried.
- With `mcp` 2.1 or later, a failed tool call showed the client only "Error
  executing tool X", hiding messages such as a bad id, an unknown or disabled
  account, a bad `since` date, a missing config file or a mail server error.
  These failures are now raised as the SDK's `ToolError`, so their message
  reaches the client again. Unexpected errors still show only the generic
  text, and every failure is still written to the audit log. ([#12])

### Security

- A line break in a `search_emails` query was sent to the mail server as the
  start of a new IMAP command, so text planted in an email could steer a
  client into commands such as `DELETE` and break the read-only promise.
  Present since 0.1.0. Folder names were not affected (they are sent encoded).
  Queries and folder names are now refused if they hold a control character
  (line breaks, NUL, tabs and the like), and the call fails before any
  connection is made. ([#12])
- `mcp` is now required as `>=2.3.0,<3`: the server only runs on 2.x (0.1.0
  already did, despite declaring `>=1.28.1`), and the upper bound keeps a
  future major release from installing unreviewed. ([#12], [#16])
- CI runs with a read-only token, the release workflow grants `contents:
  write` to its release job only, every action is pinned to a full commit SHA,
  and Dependabot proposes uv and Actions updates weekly after a 7-day
  cooldown. ([#12])

## [0.1.0] - 2026-12-08

First tagged release.

### Added

- Read-only, multi-account IMAP MCP server over stdio.
- Tools: `list_accounts`, `list_emails`, `search_emails` and `get_email`,
  each able to span every configured account in one call.
- Accounts configured in `accounts.toml` (or `IMAP_MCP_ACCOUNTS`); passwords
  are read only from the environment variable each account names.
- Messages fetched with `BODY.PEEK`, so reading never marks mail as read.
- Offline test suite, ruff, and CI on Python 3.12 and 3.13.

[Unreleased]: https://github.com/LeeFlannery/imap-mcp/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/LeeFlannery/imap-mcp/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/LeeFlannery/imap-mcp/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/LeeFlannery/imap-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/LeeFlannery/imap-mcp/releases/tag/v0.1.0
[#3]: https://github.com/LeeFlannery/imap-mcp/pull/3
[#4]: https://github.com/LeeFlannery/imap-mcp/pull/4
[#5]: https://github.com/LeeFlannery/imap-mcp/pull/5
[#7]: https://github.com/LeeFlannery/imap-mcp/pull/7
[#8]: https://github.com/LeeFlannery/imap-mcp/pull/8
[#12]: https://github.com/LeeFlannery/imap-mcp/pull/12
[#16]: https://github.com/LeeFlannery/imap-mcp/pull/16
[#20]: https://github.com/LeeFlannery/imap-mcp/pull/20
[#22]: https://github.com/LeeFlannery/imap-mcp/pull/22
[#24]: https://github.com/LeeFlannery/imap-mcp/pull/24
[@empewoow]: https://github.com/empewoow
[@kikenandez]: https://github.com/kikenandez
