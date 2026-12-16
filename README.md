# scrivener-binder

[![CI](https://github.com/antquinonez/scrivener-binder/actions/workflows/ci.yml/badge.svg)](https://github.com/antquinonez/scrivener-binder/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-informational.svg)](LICENSE)

MCP server for [Scrivener](https://www.literatureandlatte.com/scrivener/) projects:
reading, writing, statistics, and a fiction-aware lint — for **both on-disk
formats**: modern Scrivener 3 *and* the abandoned 1.x Linux/Windows beta.

Pure Python 3 stdlib. Zero dependencies. One file.

```json
"Your AI assistant" → scrivener-binder → your novel's binder, documents, stats
```

## Why this exists

The Scrivener MCP ecosystem assumes Scrivener 3. But the Linux/Windows
1.x beta — free, abandoned in 2017, and still written in today (it runs on
modern distributions via community AppImages) — left every one of its users
with projects no AI tool can read, in a format no current server writes.
scrivener-binder is the only MCP server that reads **and safely writes** that
legacy format, including the SHA-1 checksum bookkeeping the 1.x beta
validates on every open.

It is also, deliberately, the most defensive writer in the ecosystem:

```
lock check → zip backup → atomic write → verify end state → auto-rollback
```

Writers get their prose back exactly as it was, even if the write path fails
halfway.

## Tools

| Tool | Arguments | What it does |
|---|---|---|
| `scriv_scan` | `root?`, `limit?` | Find `.scriv` bundles under a directory with format + mtime |
| `scriv_list` | `project` | Binder tree with types and word counts |
| `scriv_read` | `project`, `doc` | One document's full text (by ID, UUID, title) |
| `scriv_read_all` | `project`, `max_words?` | All documents, binder order, with headers |
| `scriv_search` | `project`, `query`, `limit?` | Case-insensitive search with excerpts |
| `scriv_stats` | `project` | Totals, per-section counts, longest/recent docs, reading time |
| `scriv_lint` | `project`, `doc?`, `extra_words?` | Read-only lint: spelling, doubled words, long sentences, quote style, readability |
| `scriv_write` | `project`, `title`, `text`, `section?` | Create a new document |
| `scriv_update` | `project`, `doc`, `text` | Replace a document's text |
| `scriv_backup` | `project` | Zip the project into the backups directory |

Document references: numeric ID (1.x projects), UUID prefix, exact title, or
unique title substring. Ambiguity returns the candidates instead of guessing.

## Install

Any MCP-capable client that speaks stdio. With Vibe:

```bash
git clone https://github.com/antquinonez/scrivener-binder && cd scrivener-binder
vibe mcp add scrivener --transport stdio --command python3 --arg ./scrivener_mcp.py
```

With Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "scrivener": {
      "command": "python3",
      "args": ["/absolute/path/to/scrivener-binder/scrivener_mcp.py"]
    }
  }
}
```

There is also a plain CLI for terminal use without any AI client:

```bash
python3 scrivener_mcp.py scriv_stats '{"project": "/path/to/Novel.scriv"}'
python3 scrivener_mcp.py scriv_lint   '{"project": "/path/to/Novel.scriv", "extra_words": ["Yaldabaoth"]}'
```

Run with no arguments to start the stdio MCP server. Check what is
running with `python3 scrivener_mcp.py --version`.

### Configuration

| Environment variable | Default | Meaning |
|---|---|---|
| `SCRIVENER_BINDER_BACKUP_DIR` | `~/.local/share/scrivener-mcp/backups` | Where write backups land |
| `SCRIVENER_BINDER_BACKUP_KEEP` | `10` | Backups retained per project |

## Text format (write/update)

Mini-markdown converted to RTF in Scrivener's own conventions:

- `# Title` first line — large title; `## Heading` — section headings
- `**bold**` runs; blank lines between paragraphs; em dashes (—) encoded
  Scrivener-style

## Safety model

- **Open projects are untouchable**: `Files/user.lock` present → writes refuse
  with a clear error. Never delete the lock file to work around it.
- **Every write backs up first**: the whole bundle is zipped to the backups
  directory (names unique even within the same second; rotated per project).
- **Writes are atomic**: temp file + fsync + rename, so a crash can never
  truncate the binder or a document.
- **Every write is verified after**: the binder must parse, every document
  must decode, 1.x checksums must be complete and matching, and the new title
  must exist. Any failure restores the backup automatically.
- The server only creates or replaces document text. It never restructures
  the binder.

## Lint

`scriv_lint` is read-only (safe on open projects) and runs:

- **Spelling** via hunspell (`en_US-large` when present, else `en_US`;
  degrades gracefully when absent). Misses are split into *likely typos*
  (lowercase, rare, with excerpt) and *proper nouns / project terms*
  (capitalized or frequent — pass them via `extra_words` to accept). Fiction
  is full of invented vocabulary; the split keeps the signal above the noise.
- **Doubled words** ("the the"), including grammatical ones ("that that")
- **Long sentences** — over 45 words, or 30+ and 2.5x the document median
- **Quote style** — straight vs curly apostrophes/quotes mixed in one document
- **Readability** — Flesch reading ease and Flesch-Kincaid grade per document,
  with outliers flagged against the project median

## Testing

The regression suite is fully self-contained — it builds synthetic
Scrivener 3 and 1.x beta fixture projects from scratch, then drives the
server over stdio:

```bash
python3 tests/test_client.py
```

No Scrivener installation, no real projects, no network. Ends with
independent integrity checks (binder XML parses, 1.x checksums recompute).

## Honest comparison

Other Scrivener MCP servers exist; the standout is
[jiayun/scrivener-mcp](https://github.com/jiayun/scrivener-mcp) (Rust, 30
tools) — better at structural binder operations (delete/move/rename), trash,
compile, and a deeper readability battery (SMOG/ARI/Coleman-Liau). Use it
for those alongside this one. This server's edge: the legacy 1.x format,
the write-safety chain (backup → atomic → verify → rollback, which its
writes lack), the fiction-aware lint, and text extraction that preserves em
dashes. Writers with beta-format projects, or strong opinions about not
losing prose to a failed write, are the audience here.

## Format documentation

`FORMAT.md` documents both on-disk formats — binder XML layout, the 1.x
checksum scheme, Scrivener's RTF conventions, and the one-way conversion
trap (Scrivener 3 rewrites 1.x projects in place on open; the 1.x beta
cannot read a converted project). Back up before opening a legacy project
in Scrivener 3.

## Limitations

- Comments, inline annotations, and footnotes are embedded in RTF and come
  through as ordinary text; they are not parsed as structured objects.
- Snapshots are counted, not read. Compile settings and metadata are ignored.
- No binder restructuring (move/rename/delete) in this version.
- Tested against the Vibe MCP client and a hand-rolled JSON-RPC harness;
  both formats exercised on real projects (see the 1.x invariants in
  `AGENTS.md`). Windows paths are handled by `os.path` but untested.

## License

MIT — see `LICENSE`. `FORMAT.md` is provided as documentation; if it saves
your data, it has done its job.
