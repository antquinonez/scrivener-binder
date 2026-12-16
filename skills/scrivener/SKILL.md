---
name: scrivener
description: Load this skill whenever working with Scrivener projects (.scriv bundles) - reading prose, giving writing feedback, creating or updating documents, running word-count and structure stats, or finding projects. Provides the scrivener-binder MCP server tools (mcp_scrivener.*) and their CLI fallback.
---

# Scrivener projects: reading, writing, and stats

A local MCP server (`scrivener`) gives you structured tools for Scrivener
projects. It handles both on-disk formats: Scrivener 3 (`Files/Data/<UUID>/content.rtf`)
and the 1.x Linux/Windows beta (`Files/Docs/<ID>.rtf` with SHA-1 checksums).

## The tools

If the MCP tools are loaded this session (check with `/mcp` in clients that
have it), call them directly. Tool names are prefixed with the server name
the client used at registration:

| Tool | Use it for |
|---|---|
| `scriv_scan` | Find .scriv projects under a directory (default `~/Documents`) |
| `scriv_list` | Binder tree: every folder/document with type and word count |
| `scriv_read` | One document's text, by ID, UUID, exact title, or unique title substring |
| `scriv_read_all` | Every document in binder order (caps at `max_words`, default 60k) |
| `scriv_search` | Case-insensitive search with context excerpts |
| `scriv_stats` | Totals, per-section word counts, longest docs, recent activity, reading time |
| `scriv_write` | Create a new document (refuses open projects; zips a backup first) |
| `scriv_update` | Replace an existing document's text (same safety rules) |
| `scriv_backup` | Zip a project to the backups directory |
| `scriv_lint` | Read-only static lint: spelling (with a proper-noun candidates section), doubled words, long sentences, quote-style consistency, per-document readability |

If the MCP tools are not available in the current session, use the CLI fallback:

```bash
python3 /path/to/scrivener_mcp.py scriv_stats '{"project": "/path/to/Project.scriv"}'
```

Same tool names, same JSON arguments.

## Workflows

- Feedback on someone's writing: `scriv_scan` if unsure where projects live,
  then `scriv_list`, then `scriv_read_all` (chunked with `max_words` if
  large), `scriv_stats` for structure numbers. Do not paste the whole
  manuscript back into the chat - summarize and quote selectively.
- Before any deep feedback pass: run `scriv_lint` (read-only, safe on open
  projects), pass `extra_words` for the author's names and coinages once
  known, triage its flags, and fold real findings into the feedback with
  excerpts - relay flags with context, not just counts.
- Finding a specific passage: `scriv_search` first, then `scriv_read` on the
  hit.
- Creating a finished piece or adding a document: `scriv_write` with the
  project path, a binder `title`, the `text`, and optionally a `section`
  (container title; defaults to Draft/Manuscript).
- Revising a document: `scriv_update`, identifying it by title (or ID for 1.x
  projects). The tool replaces the full text, so read the document first.

## Text format for scriv_write / scriv_update

Mini-markdown that the server converts to RTF in Scrivener's own conventions:

- `# Title` first line - rendered as a large document title
- `## Heading` - section headings
- `**bold**` - bold runs inside paragraphs
- blank line between paragraphs; em dashes (—) are encoded Scrivener-style

## Safety rules - do not work around them

- **Writes require the project closed in Scrivener.** The server refuses when
  a lock file (`Files/user.lock`) is present. Tell the user to close the
  project, then retry. Never delete the lock file yourself.
- **Every write zips a backup first** into the server's backups directory
  (rotated, last 10 per project by default), writes atomically, then verifies
  the end state - binder parses, every document decodes, beta checksums
  complete - and restores the backup automatically if anything fails.
  Mention the backup path in your reply.
- Never edit files inside a `.scriv` bundle by hand (binder XML, RTF,
  checksums) - always go through these tools. Hand edits corrupt projects.
- Scrivener 3 converts old 1.x-format projects on open, one-way. If a
  project was converted, its numeric document IDs no longer exist; use
  titles. Back up before letting Scrivener 3 open a legacy project.

## Routing among Scrivener servers

If other Scrivener MCP servers are also registered (for example jiayun's
scrivener-mcp), route deliberately: structural binder operations (delete,
move, rename), trash recovery, compiling, and deeper readability indices to
the other server; reading prose, lint, 1.x beta-format projects, and all
writes to this one - this server's writes carry the backup/verify/rollback
chain, and its reader preserves em dashes. Take a `scriv_backup` before
letting another server touch a project.

## Limits

- Inline annotations, comments, and footnotes live inside each RTF; they come
  through as ordinary text. Snapshots are counted, not read.
- The server reads and writes documents; it does not move, rename, delete, or
  restructure binder items, and it does not restyle text.

For server internals, format archaeology, testing, and maintenance, see
`README.md`, `FORMAT.md`, and `AGENTS.md` in the scrivener-binder repository.
