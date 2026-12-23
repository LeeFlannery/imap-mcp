# Security policy

imap-mcp reads your mail, so security reports matter. Thank you for taking
the time.

## Reporting a vulnerability

Please don't open a public issue. Report it privately through GitHub:
go to the [Security tab](https://github.com/LeeFlannery/imap-mcp/security)
and choose **Report a vulnerability**. That opens a private thread between
you and the maintainer.

Include what you can: the version or commit, the tool and arguments
involved, what happens, and what you expected. Redact real addresses and
message content.

Things that count, for example:

- Anything that changes a mailbox: sends, deletes, moves, flags, or marks
  mail as read. The server promises never to.
- A way for a tool argument, or text in an email, to reach the IMAP server
  as a command.
- `save_attachment` writing outside `IMAP_MCP_ATTACHMENT_DIR`, or
  overwriting a file it shouldn't.
- Passwords, message bodies or attachment contents leaking into logs,
  errors, or the audit log.

## Supported versions

Only the latest 0.x release gets security fixes.

## What to expect

I'll reply within a week. Fixes go out as a patch release, and the
CHANGELOG credits you under **Security** if you'd like that.
