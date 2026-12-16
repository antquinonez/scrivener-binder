# Scrivener on-disk project formats

Reverse-engineered notes, verified against real projects on disk. A Scrivener
"file" is not a file: a `.scriv` is a **directory bundle** containing a binder
XML plus one content file per document. Everything an external tool needs to
read — or safely write — a project is inside that bundle, which is why this
server needs no Scrivener installation.

There are two on-disk families.

## Common concepts

- `<Name>.scriv/` — the project bundle.
- `<Name>.scrivx` — the binder: XML describing the document tree.
- Text documents are RTF; Scrivener's RTF has recognizable conventions
  (below).
- `Files/user.lock` exists while the project is open in the application.
  Tools that write should refuse when it is present and never delete it.
- Binder XML root is `<ScrivenerProject ...>` containing `<Binder>` of
  nested `<BinderItem>` elements. Each item carries `Created`/`Modified`
  timestamps, a `Type` (`DraftFolder`, `Folder`, `Text`, `Trash`, ...),
  a `<Title>`, `<MetaData>`, optional `<TextSettings>`, and — when it holds
  children — a `<Children>` element containing further nested
  `<BinderItem>`s.

## Scrivener 3 (modern)

Recognizable by `Files/Data/` existing and binder attributes like
`Version="2.0"` / `Creator="SCRWIN-3.x"` / `SCRMAC`.

- Items are keyed by **UUID**; children nest through `<Children>`.
- A text document's content lives at
  `Files/Data/<UUID>/content.rtf` — also `content.txt` (plain-text
  documents) and `content.mmd` (MultiMarkdown).
- Also present: `Snapshots/` (saved versions), `Files/search.indexes`
  (rebuilt by the app on open), `Files/binder.autosave` +
  `Files/binder.backup`, `Files/styles.xml`, `Settings/*`.
- The trash is a binder item with `Type="Trash"`.
- No checksum file: content integrity is not tracked externally.

## Scrivener 1.x Linux/Windows beta (legacy)

Recognizable by `Files/Docs/` and binder attributes like `Version="1.5"`
with `Creator="SCRLIN-1.9.x"` (Linux beta) or `SCRWIN-1.x`; `Files/version.txt`
contains `18`.

- Items carry **both** an integer `ID` and a `UUID`. The `ID` names the
  content file: `Files/Docs/<ID>.rtf`. IDs are allocated as
  `max(existing) + 1`.
- `Files/Docs/docs.checksum` tracks integrity: one line per document,
  `<name.rtf>=<sha1-of-file>`, e.g.

  ```
  3.rtf=f1c9c2744dd9d2a3d5443a3e29ba13bc4a92ff12
  ```

  A file without a checksum entry (or vice versa) is a broken state — the
  beta validates these. **Any external write must refresh the checksums**;
  the safe approach is recomputing every entry from actual file contents
  after each mutation, sorted by numeric ID.
- The Linux beta (1.9.0.1, abandoned 2017, free) still runs on modern
  distributions via community AppImages, so these projects are alive in the
  wild.

## RTF conventions Scrivener writes

Header shape (1.x shown; 3.x similar):

```
{\rtf1\ansi\ansicpg1252\uc1\deff0
{\fonttbl{\f0\fnil\fcharset1252\fprq2 IBM Plex Sans;}}
{\colortbl;\red0\green0\blue0;\red255\green255\blue255;}
\paperw12240\paperh15840\margl1800\margr1800\margt1440\margb1440\fet2\ftnbj\aenddoc
```

- Body text is `fs28` (14 pt); section headings `fs36`; document titles
  `fs42`, bold.
- Em dashes are encoded as ` \hich\f0 \emdash \loch\f0 ` — note that the
  `\hich`/`\loch` markers delimit high-ANSI runs, and because the encoder
  pads the sequence with spaces, decoded text shows a **double space around
  em dashes** in both real Scrivener files and faithful re-encodings.
  Round-trip tooling should preserve the dash and normalize whitespace
  before analyzing it.
- Paragraphs are separated by `\par`; the 1.x exporter typically writes an
  empty `\par\plain` line between blocks.
- Bold is carried by `{\f0\fs28\b1 ...}` groups; attributes repeat per run.

## The one-way conversion trap

Opening a 1.x project in Scrivener 3 **converts it in place**: `Files/Data/`
is created, `Files/Docs/` is removed, the binder is rewritten with
UUID-keyed items, and the numeric IDs cease to exist. The 1.x beta
**cannot open a converted project**. There is no downgrade path.

Practical rules:

- Back up a legacy project before letting Scrivener 3 anywhere near it.
- Tools should support *both* layouts and key documents by title when a
  project may have been converted (numeric IDs are 1.x-only).

## Safety notes for external tooling

1. Refuse writes while `Files/user.lock` exists; never delete it to get
   around the refusal.
2. Never hand-edit binder XML — splice. `<Children>` blocks nest, so
   insertion points must be found with token-depth matching, not string
   positions.
3. Write atomically: temp file + `fsync` + rename, so a crash cannot
   truncate the binder.
4. Take a zip backup of the bundle before any mutation; verify the end
   state after (binder parses, every document decodes, 1.x checksums
   complete and matching); restore the backup automatically on failure.
5. Scrivener rebuilds its search index on next open, so new documents
   become searchable in the app after that — stale `search.indexes` is
   harmless.
