# Contributing to imap-mcp

Thanks for helping. This file covers how changes get into `main`.

## The read-only contract

imap-mcp never changes a mailbox. Every folder is opened with `EXAMINE`, and
every fetch uses `BODY.PEEK` (`mark_seen=False`). A change that sends, deletes,
moves, flags, or marks mail as read will not be merged, however it is gated.
The test suite locks this in. Don't loosen those tests to make a change pass.

## Every change goes through a pull request

`main` is protected. Nobody pushes to it directly, maintainers included.

1. Fork the repo (or branch, if you have write access).
2. Name the branch for the change: `feat/attachments`, `fix/gmail-all-mail`,
   `docs/install`.
3. Open a pull request against `main`.
4. CI must pass: `ruff check`, `ruff format --check`, and `pytest` on Python
   3.12 and 3.13.

Keep a pull request to one change. Two unrelated fixes are two pull requests.

## Run the checks locally

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

The tests use a fake IMAP layer, so they need no network and no accounts. Never
commit `accounts.toml` or anything credential-shaped. `.gitignore` covers the
usual names.

## Commit messages

Commits are merged as they are, so each message is part of the project's
history. We use [Conventional Commits](https://www.conventionalcommits.org/):

```text
<type>(<optional scope>): <what changed, imperative, lowercase>

<why it changed: the problem, the decision, anything a reviewer
or a future reader needs that the diff doesn't show>
```

Types:

| Type | Use it for |
|---|---|
| `feat` | A new tool, option, or behavior users can see |
| `fix` | A bug fix |
| `docs` | README, CONTRIBUTING, docstrings |
| `test` | Tests only |
| `refactor` | A code change with no change in behavior |
| `build` | Packaging, `pyproject.toml`, dependencies |
| `ci` | GitHub Actions |
| `chore` | Anything else that isn't user-facing |

Add `!` after the type, and a `BREAKING CHANGE:` line in the body, when a
change breaks an existing tool's arguments or output, for example
`feat!: require folder on get_email`.

Good:

```text
fix(accounts): name the account when its password variable is missing

The server failed with a bare KeyError, so anyone with several accounts
had to guess which entry in accounts.toml was wrong.
```

Not good: `update`, `fixes`, `wip`. When review asks for changes, either fold
them into the commit they belong to or say what changed:
`fix: make folder required on get_email`.

## Reporting bugs

Open an issue with your provider (Gmail, Fastmail, Migadu, self-hosted, ...),
the tool you called, and what you expected. Redact addresses and message
content.
