# AGENTS.md - scrivener-binder

Notes for AI agents working on this repository. The server is a single file
(`scrivener_mcp.py`) used daily by a working writer; favor reliability over
features, and read `FORMAT.md` before touching anything format-related.

## What this is

A stdio MCP server exposing read/write/stats/lint tools for Scrivener
projects, in both on-disk formats (Scrivener 3 and the 1.x Linux/Windows
beta). Entry points: `serve()` (MCP stdio, the default) and `cli()`
(`scrivener_mcp.py <tool> '<json>'`). The companion skill for Vibe-style
agents is `skills/scrivener/SKILL.md` - update it whenever tool behavior
changes, together with `README.md`.

## Architecture map (scrivener_mcp.py)

- **RTF decode** - `rtf_to_text()`: hand-rolled decoder. Skips known
  destinations (`SKIP_DESTS`: fonttbl, colortbl, stylesheets, pictures...),
  handles `\'xx` cp1252 hex, `\uNNNN` with one fallback byte, `\emdash` and
  friends. Change with care: it must round-trip against real Scrivener RTF.
- **RTF encode** - `text_to_rtf()` + `rtf_escape()` + `rtf_runs()`: converts
  mini-markdown (`# `, `## `, `**`) into the RTF conventions Scrivener's own
  exporter uses (`\hich ... \emdash ... \loch` for dashes, fs42 titles,
  fs36 headings, fs28 body).
- **Project model** - `detect_format()` (`v3` = Files/Data, `beta` =
  Files/Docs), `load_binder()`, `doc_file()` (must return `None` for binder
  containers and missing files - never a non-existent path), `resolve_doc()`
  (ID -> UUID prefix -> exact title -> unique substring; ambiguity lists
  candidates).
- **Splicing** - `insert_item_xml()` uses token-depth matching
  (`match_close()`), not string positions, because `<Children>` blocks nest.
  `touch_root_attrs()` refreshes the binder's `Modified`/`ModID`.
- **Safety** - `lock_check()` before any mutation; `backup_project()` zips
  the bundle (minus `user.lock`) to `BACKUP_DIR` (env
  `SCRIVENER_BINDER_BACKUP_DIR`, default
  `~/.local/share/scrivener-mcp/backups`) before writing, rotating to
  `BACKUP_KEEP` (env `SCRIVENER_BINDER_BACKUP_KEEP`, default 10) per project.
- **Checksums** - beta-format writes must end with `refresh_beta_checksums()`;
  the 1.x beta validates `Files/Docs/docs.checksum` (`<name>=<sha1>` per
  line, recomputed from file contents).
- **Lint** - `tool_lint` + `hunspell_misses()`: the ONLY subprocess the server
  may spawn (`hunspell -l`, 120 s timeout, returns `None` when unavailable -
  degrade to a report note, never raise). `extra_words` filtering is
  case-insensitive and done in Python, not via personal dictionaries.
  Em dashes and spacing are normalized before checks: the RTF round-trip
  doubles spaces around dashes and must not create lint noise.
- **MCP dispatch** - `handle_request()`: newline-delimited JSON-RPC 2.0.
  Echo the client's `protocolVersion` in `initialize`; tool errors go back as
  results with `isError: true` (only protocol errors use JSON-RPC errors).
  All server output to stdout must be protocol JSON - diagnostics go to
  stderr only.

## Invariants

1. **Pure stdlib.** No pip dependencies, ever. Runs on the system python3.
2. **Both formats stay supported.** Any change to reading or writing must be
   tested against a Scrivener 3 project AND a 1.x beta project. The beta
   format is this server's reason to exist.
3. **Never write into an open project.** The lock check comes before the
   backup, which comes before any file mutation.
4. **Every mutation is atomic and verified.** Writes go through
   `_write_atomic` (temp + fsync + os.replace), then `verify_project` must
   pass (binder parses, all documents decode, beta checksums complete and
   matching, expected title present); on any failure `_restore_backup` wipes
   and re-extracts the pre-write backup. Never bypass this chain.
5. **Backups are bounded and unique**: `backup_project` gives same-second
   backups distinct names and rotates per project.
6. **Never delete `user.lock`** or bypass the safety order, including in
   tests. The lock refusal test fabricates a lock on a synthetic fixture -
   no test may depend on or mutate a real project.
7. **The regression suite must be green before you're done**: see Testing.

## Testing

`tests/test_client.py` is fully self-contained: it builds synthetic
Scrivener 3 and 1.x beta fixture projects from scratch (using the server's
own RTF encoder), spawns the server over stdio, and runs 24 checks:
handshake, tools/list, scan, list/read/search/stats on both formats, lock
refusal, write/update/round-trip on both formats (with verification and
backup rotation asserted), and `scriv_lint` (a planted typo, the proper-noun
section, the readability table, and single-document lint with `extra_words`
suppression). It ends with independent integrity checks (binder XML parses,
beta checksums recompute). Backups are herded into a temp directory via
`SCRIVENER_BINDER_BACKUP_DIR`. Run:

```bash
python3 tests/test_client.py
```

No Scrivener installation, no real projects, no network.

## Style

Match the existing file: stdlib only, explicit error messages that tell the
caller what to do next (e.g. "close the project in the app first"). Comments
explain format quirks, not the obvious. Keep the single-file layout - it is
a feature, not an accident; split only past ~1500 lines.
