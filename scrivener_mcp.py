#!/usr/bin/env python3
"""Scrivener MCP server - read, write, and run stats on Scrivener projects.

Supports both on-disk formats:
  - Scrivener 3 (binder in <name>.scrivx with UUID items; text in Files/Data/<UUID>/content.rtf)
  - Scrivener 1.x Linux/Windows beta (binder in <name>.scrivx with ID items; text in
    Files/Docs/<ID>.rtf, integrity tracked in Files/Docs/docs.checksum as SHA-1 lines)

Pure stdlib. Speaks MCP over stdio with newline-delimited JSON-RPC 2.0.
Writes refuse locked (open) projects and zip a backup before mutating anything.

CLI mode (outside MCP): scrivener_mcp.py <tool-name> '<json-arguments>'
"""
import sys, os, re, json, uuid, hashlib, zipfile, datetime, subprocess, shutil
from xml.etree import ElementTree as ET

SERVER_NAME = "scrivener-mcp"
SERVER_VERSION = "1.1.0"
PROTOCOL_VERSION = "2024-11-05"
BACKUP_DIR = os.environ.get("SCRIVENER_BINDER_BACKUP_DIR") or os.path.expanduser("~/.local/share/scrivener-mcp/backups")
try:
    BACKUP_KEEP = int(os.environ.get("SCRIVENER_BINDER_BACKUP_KEEP") or 10)  # per project; pruned on each new backup
except ValueError:
    BACKUP_KEEP = 10


class ToolError(Exception):
    pass


# ---------------------------------------------------------------- RTF decode

SKIP_DESTS = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object",
              "generator", "themedata", "colorschememapping", "datastore",
              "listtable", "listoverridetable", "rsidtbl", "mmathpr",
              "latentstyles", "xmlnstbl", "filetbl", "revtbl", "pntext",
              "header", "footer", "shpinst", "nonshppict", "shpict", "shprslt",
              "ftnsep", "ftnsepc"}


def rtf_to_text(s):
    out = []
    i = 0
    depth = 0
    ign = None
    n = len(s)
    while i < n:
        c = s[i]
        if c == "{":
            depth += 1
            j = i + 1
            while s[j:j + 1] in " \t":
                j += 1
            m = re.match(r"\\([a-zA-Z]+)", s[j:])
            if s[j:j + 2] == "\\*" or (m and m.group(1).lower() in SKIP_DESTS):
                ign = depth
            i += 1
        elif c == "}":
            if ign == depth:
                ign = None
            depth -= 1
            i += 1
        elif c == "\\":
            m = re.match(r"\\u(-?\d+)", s[i:])
            if m:
                if ign is None:
                    out.append(chr(int(m.group(1)) & 0x10FFFF))
                i += m.end()
                if s[i:i + 2] == "\\'":
                    i += 4
                continue
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)?[ ]?", s[i:])
            if m:
                w = m.group(1)
                if ign is None:
                    if w in ("par", "line"):
                        out.append("\n")
                    elif w == "tab":
                        out.append("\t")
                    elif w == "emdash":
                        out.append("\u2014")
                    elif w == "endash":
                        out.append("\u2013")
                    elif w == "bullet":
                        out.append("\u2022")
                i += m.end()
                continue
            if s[i + 1:i + 2] == "'":
                if ign is None:
                    out.append(chr(int(s[i + 2:i + 4], 16)))
                i += 4
                continue
            if s[i + 1:i + 2] in "{}\\":
                if ign is None:
                    out.append(s[i + 1])
                i += 2
                continue
            i += 1
            continue
        else:
            if ign is None:
                out.append(c)
            i += 1
    return "".join(out)


# ---------------------------------------------------------------- RTF encode

def rtf_escape(t):
    out = []
    for ch in t:
        if ch == "\u2014":
            out.append(" \\hich\\f0 \\emdash \\loch\\f0 ")
        elif ch == "\u2013":
            out.append(" \\hich\\f0 \\endash \\loch\\f0 ")
        elif ch in "\\{}":
            out.append("\\" + ch)
        elif ord(ch) < 128:
            out.append(ch)
        else:
            out.append("\\u%d?" % ord(ch))
    return "".join(out)


def rtf_runs(text):
    """Split on ** markers; return list of (bold, text)."""
    rs = []
    bold = False
    for part in text.split("**"):
        if part:
            rs.append((bold, part))
        bold = not bold
    return rs


def text_to_rtf(text, font="IBM Plex Sans"):
    """Mini-markdown -> RTF: '# ' title, '## ' headings, '**' bold, paragraphs."""
    rtf = ["{\\rtf1\\ansi\\ansicpg1252\\uc1\\deff0",
           "{\\fonttbl{\\f0\\fnil\\fcharset1252\\fprq2 %s;}}" % font,
           "{\\colortbl;\\red0\\green0\\blue0;\\red255\\green255\\blue255;}",
           "\\paperw12240\\paperh15840\\margl1800\\margr1800\\margt1440\\margb1440\\fet2\\ftnbj\\aenddoc",
           "\\pgnrestart\\pgnstarts0"]
    title_done = False
    for raw in text.strip().split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# ") and not title_done:
            rtf.append("\\pard\\plain \\ltrch\\loch {\\f0\\fs42\\b1 " + rtf_escape(line[2:]) + "}")
            rtf.append("\\par\\pard\\plain \\ltrch\\loch \\f0\\fs28\\b0\\i0")
            title_done = True
        elif line.startswith("## "):
            rtf.append("\\par\\pard\\plain \\sa200\\ltrch\\loch {\\f0\\fs36\\b0 " + rtf_escape(line[3:]) + "}")
        else:
            grp = "".join("{\\f0\\fs28\\b%s\\i0 %s}" % ("1" if b else "0", rtf_escape(t)) for b, t in rtf_runs(line))
            rtf.append("\\par\\plain " + grp)
    rtf.append("\\par\\plain \\f0\\fs28\\b0\\i0}")
    return "\n".join(rtf) + "\n"


# ---------------------------------------------------------------- project model

def now_stamp():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def find_scrivx(project):
    if not os.path.isdir(project):
        raise ToolError("not a Scrivener project directory: %s" % project)
    for f in os.listdir(project):
        if f.endswith(".scrivx"):
            return os.path.join(project, f)
    raise ToolError("no .scrivx binder found in %s" % project)


def detect_format(project):
    if os.path.isdir(os.path.join(project, "Files", "Data")):
        return "v3"
    if os.path.isdir(os.path.join(project, "Files", "Docs")):
        return "beta"
    raise ToolError("unrecognized project layout (no Files/Data or Files/Docs): %s" % project)


def load_binder(project):
    fmt = detect_format(project)
    tree = ET.parse(find_scrivx(project))
    binder = tree.getroot().find("Binder")
    if binder is None:
        raise ToolError("binder element missing in %s" % project)
    return fmt, binder


def doc_file(project, fmt, item):
    if fmt == "beta":
        p = os.path.join(project, "Files", "Docs", item.get("ID") + ".rtf")
        return p if os.path.exists(p) else None
    d = os.path.join(project, "Files", "Data", item.get("UUID"))
    for name in ("content.rtf", "content.txt", "content.mmd"):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


def doc_text(project, fmt, item):
    p = doc_file(project, fmt, item)
    if p is None:
        return None
    if p.endswith(".rtf"):
        return rtf_to_text(open(p, encoding="latin-1").read())
    return open(p, encoding="utf-8", errors="replace").read()


def item_title(item):
    t = item.find("Title")
    return (t.text or "") if t is not None else ""


def is_trash(item):
    return item.get("Type") == "Trash" or item_title(item) == "Trash"


def iter_items(item, depth=0, in_trash=False):
    yield item, depth, in_trash
    if is_trash(item):
        return
    ch = item.find("Children")
    if ch is not None:
        for c in ch.findall("BinderItem"):
            yield from iter_items(c, depth + 1, in_trash or is_trash(item))


def iter_binder_flat(binder):
    for root_item in binder.findall("BinderItem"):
        for item, _depth, _trash in iter_items(root_item):
            yield item


def resolve_doc(project, ref, exclude_trash=True):
    """Resolve a document by numeric ID (beta), UUID prefix, exact title, or unique title substring."""
    fmt, binder = load_binder(project)
    candidates = []
    for it in iter_binder_flat(binder):
        if is_trash(it) and exclude_trash:
            continue
        candidates.append(it)
    ref = str(ref).strip()
    exact = []
    for it in candidates:
        if fmt == "beta" and it.get("ID") == ref:
            exact.append(it)
        if len(ref) >= 8 and (it.get("UUID") or "").lower().startswith(ref.lower()):
            exact.append(it)
        if item_title(it) == ref:
            exact.append(it)
    exact = [it for it in exact if doc_file(project, fmt, it) is not None]
    if len(exact) == 1:
        return fmt, exact[0]
    if len(exact) > 1:
        names = ", ".join(sorted({item_title(e) or "(untitled)" for e in exact}))
        raise ToolError("ambiguous document reference '%s': matches %s" % (ref, names))
    sub = [it for it in candidates if ref.lower() in item_title(it).lower()
           and doc_file(project, fmt, it) is not None]
    if len(sub) == 1:
        return fmt, sub[0]
    if not sub:
        raise ToolError("no document matches '%s'" % ref)
    names = ", ".join(sorted({item_title(s) or "(untitled)" for s in sub})[:10])
    raise ToolError("'%s' matches several documents: %s" % (ref, names))


# ---------------------------------------------------------------- safety

def lock_check(project):
    for p in (os.path.join(project, "Files", "user.lock"), os.path.join(project, "user.lock")):
        if os.path.exists(p):
            raise ToolError("project appears to be open in Scrivener (lock file present): %s - "
                            "close the project in the app first" % project)


def backup_project(project):
    project = os.path.abspath(project)
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    name = os.path.basename(project).replace(".scriv", "")
    dest = os.path.join(BACKUP_DIR, "%s-%s.zip" % (name, stamp))
    n = 1
    while os.path.exists(dest):
        dest = os.path.join(BACKUP_DIR, "%s-%s-%d.zip" % (name, stamp, n))
        n += 1
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _dirs, files in os.walk(project):
            for f in files:
                if f == "user.lock":
                    continue
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, project))
    prefix = name + "-"
    old_backups = sorted(
        [f for f in os.listdir(BACKUP_DIR) if f.startswith(prefix) and f.endswith(".zip")],
        key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f)))
    for old in old_backups[:-BACKUP_KEEP]:
        os.remove(os.path.join(BACKUP_DIR, old))
    return dest


def _write_atomic(path, data, encoding="utf-8"):
    """Write via temp file + atomic rename so a crash can never truncate a real file."""
    tmp = path + ".mcp-tmp"
    with open(tmp, "w", encoding=encoding) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _restore_backup(project, zip_path):
    """Wipe the project directory and re-extract the backup zip over it."""
    project = os.path.abspath(project)
    with zipfile.ZipFile(zip_path) as z:
        count = len(z.namelist())
    shutil.rmtree(project, ignore_errors=True)
    os.makedirs(project, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(project)
    return count


def verify_project(project, expect_title=None):
    """Post-write end-state check: binder XML parses, every document decodes,
    beta checksums are complete and correct, and (optionally) a title exists."""
    fmt, binder = load_binder(project)
    docs = 0
    for it in iter_binder_flat(binder):
        if doc_file(project, fmt, it) is None:
            continue
        doc_text(project, fmt, it)
        docs += 1
    if fmt == "beta":
        docs_dir = os.path.join(project, "Files", "Docs")
        listed = {}
        for line in open(os.path.join(docs_dir, "docs.checksum")):
            name, sha = line.strip().split("=")
            listed[name] = sha
        for f in os.listdir(docs_dir):
            if f.endswith(".rtf") and f not in listed:
                raise ToolError("integrity: %s has no checksum entry" % f)
        for name, sha in listed.items():
            p = os.path.join(docs_dir, name)
            if not os.path.exists(p):
                raise ToolError("integrity: checksum entry without file: %s" % name)
            real = hashlib.sha1(open(p, "rb").read()).hexdigest()
            if real != sha:
                raise ToolError("integrity: checksum mismatch for %s" % name)
    if expect_title is not None:
        if not any(item_title(it) == expect_title for it in iter_binder_flat(binder)):
            raise ToolError("integrity: expected document '%s' not in binder" % expect_title)
    return fmt, binder, docs


# ---------------------------------------------------------------- binder splicing

def match_close(s, open_tok, close_tok, from_idx):
    """Index of the close token matching the block opening at from_idx."""
    depth = 0
    for m in re.finditer(re.escape(open_tok) + "|" + re.escape(close_tok), s[from_idx:]):
        if m.group(0) == open_tok:
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return from_idx + m.start()
    raise ToolError("malformed binder XML: unmatched %s" % open_tok)


def refresh_beta_checksums(project):
    docs_dir = os.path.join(project, "Files", "Docs")
    entries = []
    for f in os.listdir(docs_dir):
        if f.endswith(".rtf"):
            sha = hashlib.sha1(open(os.path.join(docs_dir, f), "rb").read()).hexdigest()
            entries.append((f, sha))
    entries.sort(key=lambda e: int(e[0].split(".")[0]))
    with open(os.path.join(docs_dir, "docs.checksum"), "w") as f:
        for name, sha in entries:
            f.write("%s=%s\n" % (name, sha))


def find_container(binder, section):
    """Return the binder element to write into (a container/folder)."""
    items = list(iter_binder_flat(binder))
    if section:
        for it in items:
            if item_title(it) == section:
                return it
        raise ToolError("section '%s' not found" % section)
    for it in items:
        if item_title(it) in ("Draft", "Manuscript"):
            return it
    for it in items:
        if it.find("Children") is not None and not is_trash(it) and item_title(it) != "Research":
            return it
    raise ToolError("no container found to write into")


def insert_item_xml(scrivx, container, item_xml):
    """Splice a new BinderItem into the container's Children block; return new scrivx text."""
    attr = "UUID" if container.get("UUID") else "ID"
    key = container.get(attr)
    start = None
    for m in re.finditer(r"<BinderItem ", scrivx):
        head = scrivx[m.start():scrivx.find(">", m.start())]
        if re.search(attr + r'="' + re.escape(key) + '"', head):
            start = m.start()
            break
    if start is None:
        raise ToolError("container not found in binder XML")
    item_close = match_close(scrivx, "<BinderItem", "</BinderItem>", start)
    block = scrivx[start:item_close]
    ch = block.find("<Children>")
    if ch >= 0:
        real_ch = start + ch
        ch_close = match_close(scrivx, "<Children>", "</Children>", real_ch)
        return scrivx[:ch_close] + item_xml + scrivx[ch_close:]
    # container has no Children element yet: add one before its own close tag
    line_start = scrivx.rfind("\n", 0, item_close)
    base_indent = re.match(r"[ \t]*", scrivx[line_start + 1:]).group(0)
    new_children = ("\n" + base_indent + "<Children>\n" + item_xml.strip("\n") + "\n"
                    + base_indent + "</Children>\n" + base_indent)
    return scrivx[:item_close] + new_children + scrivx[item_close:]


def touch_root_attrs(scrivx):
    return re.sub(r'Modified="[^"]*" ModID="[^"]*"',
                  'Modified="%s" ModID="%s"' % (now_stamp(), str(uuid.uuid4()).upper()),
                  scrivx, count=1)


def do_write(project, title, text, section=None):
    fmt, binder = load_binder(project)
    lock_check(project)
    scrivx_path = find_scrivx(project)
    scrivx = open(scrivx_path, encoding="utf-8").read()
    container = find_container(binder, section)
    now = now_stamp()
    rtf = text_to_rtf(text)
    if fmt == "beta":
        ids = [int(it.get("ID")) for it in iter_binder_flat(binder) if it.get("ID", "").isdigit()]
        new_id = str(max(ids) + 1) if ids else "1"
        target = os.path.join(project, "Files", "Docs", new_id + ".rtf")
        if os.path.exists(target):
            raise ToolError("collision: Files/Docs/%s.rtf already exists" % new_id)
        uid = str(uuid.uuid4()).upper()
        item_xml = ('<BinderItem ID="%s" UUID="%s" Created="%s" Modified="%s" Type="Text">\n'
                    "<Title>%s</Title>\n"
                    "<MetaData>\n<IncludeInCompile>Yes</IncludeInCompile>\n</MetaData>\n"
                    "<TextSettings>\n<Target Type=\"Words\">0</Target>\n</TextSettings>\n"
                    "</BinderItem>") % (new_id, uid, now, now, title)
    else:
        uid = str(uuid.uuid4()).upper()
        new_id = None
        target = os.path.join(project, "Files", "Data", uid, "content.rtf")
        item_xml = ('<BinderItem UUID="%s" Created="%s" Modified="%s" Type="Text">\n'
                    "<Title>%s</Title>\n"
                    "<MetaData>\n<IncludeInCompile>Yes</IncludeInCompile>\n</MetaData>\n"
                    "<TextSettings>\n<TextSelection>0,0</TextSelection>\n<Target Type=\"Words\">0</Target>\n</TextSettings>\n"
                    "</BinderItem>") % (uid, now, now, title)
    backup = backup_project(project)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _write_atomic(target, rtf, "latin-1")
        indent = "                "
        new_scrivx = insert_item_xml(scrivx, container, "\n" + indent + item_xml + "\n" + indent[:-4])
        new_scrivx = touch_root_attrs(new_scrivx)
        _write_atomic(scrivx_path, new_scrivx)
        if fmt == "beta":
            refresh_beta_checksums(project)
        _fmt, _binder, docs = verify_project(project, title)
    except Exception as e:
        _restore_backup(project, backup)
        raise ToolError("write failed and was rolled back from backup: %s" % e)
    return ("created document '%s' (%s %s) in section '%s'; verified: binder parses, "
            "%d documents decode cleanly\nbackup: %s") % (
        title, "ID" if fmt == "beta" else "UUID",
        new_id if fmt == "beta" else uid, item_title(container), docs, backup)


def do_update(project, ref, text):
    fmt, item = resolve_doc(project, ref)
    lock_check(project)
    backup = backup_project(project)
    p = doc_file(project, fmt, item)
    rtf = text_to_rtf(text)
    try:
        _write_atomic(p, rtf, "latin-1")
        if fmt == "beta":
            refresh_beta_checksums(project)
        _fmt, _binder, docs = verify_project(project)
    except Exception as e:
        _restore_backup(project, backup)
        raise ToolError("update failed and was rolled back from backup: %s" % e)
    return ("updated document '%s'; verified: binder parses, %d documents decode cleanly\n"
            "backup: %s") % (item_title(item) or ref, docs, backup)


# ---------------------------------------------------------------- tools

def tool_scan(args):
    root = os.path.expanduser(args.get("root") or "~/Documents")
    limit = int(args.get("limit") or 40)
    root = os.path.abspath(root)
    found = []
    for dirpath, dirnames, _files in os.walk(root):
        if dirpath.endswith(".scriv"):
            if any(f.endswith(".scrivx") for f in os.listdir(dirpath)):
                found.append(dirpath)
                if len(found) >= limit:
                    break
            dirnames[:] = []
    lines = []
    for proj in sorted(found, key=lambda p: -os.path.getmtime(p)):
        try:
            fmt, _ = load_binder(proj)
            fmt_name = "Scrivener 3" if fmt == "v3" else "1.x beta"
        except Exception as e:
            fmt_name = "unreadable (%s)" % e
        mtime = datetime.datetime.fromtimestamp(os.path.getmtime(proj)).strftime("%Y-%m-%d")
        lines.append("%s  %s  [%s]" % (mtime, proj, fmt_name))
    return "%d projects under %s:\n%s" % (len(lines), root, "\n".join(lines))


def tool_list(args):
    project = os.path.expanduser(args["project"])
    fmt, binder = load_binder(project)
    total = 0
    docs = 0
    lines = []
    for root_item in binder.findall("BinderItem"):
        for item, depth, in_trash in iter_items(root_item):
            title = item_title(item) or "(untitled)"
            if doc_file(project, fmt, item) is None:
                lines.append("  " * depth + title + "/")
            else:
                w = len((doc_text(project, fmt, item) or "").split())
                mark = " [Trash]" if in_trash else ""
                lines.append("  " * depth + "%s  [%s]%s  %d words" % (title, item.get("Type"), mark, w))
                if not in_trash:
                    total += w
                    docs += 1
    return "\n".join(lines) + "\n\n%d text documents, %d words (format: %s)" % (
        docs, total, "Scrivener 3" if fmt == "v3" else "1.x beta")


def tool_read(args):
    project = os.path.expanduser(args["project"])
    fmt, item = resolve_doc(project, args["doc"])
    txt = doc_text(project, fmt, item)
    if txt is None:
        raise ToolError("document has no content file")
    return "== %s ==\n\n%s" % (item_title(item) or "(untitled)", txt.strip())


def tool_read_all(args):
    project = os.path.expanduser(args["project"])
    max_words = int(args.get("max_words") or 60000)
    parts = []
    total = 0
    remaining = []
    for fmt, binder, item, depth, in_trash in project_docs(project):
        if doc_file(project, fmt, item) is None:
            continue
        txt = doc_text(project, fmt, item) or ""
        w = len(txt.split())
        if total + w > max_words:
            remaining.append((item_title(item) or "(untitled)", w))
            continue
        total += w
        parts.append("## [%s] (%d words)\n\n%s" % (item_title(item) or "(untitled)", w, txt.strip()))
    out = "\n\n---\n\n".join(parts)
    if remaining:
        out += ("\n\n[truncated: %d more documents (%s) - raise max_words "
                "or read them individually]") % (len(remaining), ", ".join(t for t, _ in remaining[:8]))
    return out


def tool_search(args):
    project = os.path.expanduser(args["project"])
    query = args["query"]
    limit = int(args.get("limit") or 25)
    hits = []
    ql = query.lower()
    for fmt, binder, item, depth, in_trash in project_docs(project, include_trash=False):
        p = doc_file(project, fmt, item)
        if p is None:
            continue
        txt = doc_text(project, fmt, item)
        if txt is None:
            continue
        for m in re.finditer(re.escape(ql), txt.lower()):
            start = max(0, m.start() - 80)
            end = min(len(txt), m.end() + 80)
            excerpt = txt[start:end].replace("\n", " ")
            hits.append("[%s] ...%s..." % (item_title(item) or "(untitled)", excerpt))
            if len(hits) >= limit:
                return "%d+ matches for '%s':\n\n%s" % (limit, query, "\n\n".join(hits))
    if not hits:
        return "no matches for '%s'" % query
    return "%d matches for '%s':\n\n%s" % (len(hits), query, "\n\n".join(hits))


def tool_stats(args):
    project = os.path.expanduser(args["project"])
    fmt, binder = load_binder(project)
    rows = []
    sections = []
    grand = 0
    untitled = 0
    for root_item in binder.findall("BinderItem"):
        sec = item_title(root_item) or "(untitled)"
        sec_words = 0
        for item, depth, in_trash in iter_items(root_item):
            if in_trash or doc_file(project, fmt, item) is None:
                continue
            w = len((doc_text(project, fmt, item) or "").split())
            if not item_title(item):
                untitled += 1
            rows.append((item_title(item) or "(untitled)", w, item.get("Modified") or ""))
            sec_words += w
            grand += w
        sections.append((sec, sec_words))
    out = []
    out.append("PROJECT: %s  [%s]" % (os.path.basename(project), "Scrivener 3" if fmt == "v3" else "1.x beta"))
    out.append("Total: %d words (~%d min read at 250 wpm)" % (grand, max(1, grand // 250)))
    out.append("Documents with text: %d   untitled: %d" % (len(rows), untitled))
    out.append("")
    out.append("By section:")
    for sec, w in sorted(sections, key=lambda kv: -kv[1]):
        out.append("  %-24s %6d words" % (sec[:24], w))
    out.append("")
    out.append("Longest documents:")
    for title, w, _ in sorted(rows, key=lambda r: -r[1])[:5]:
        if w > 0:
            out.append("  %-34s %6d words" % (title[:34], w))
    out.append("")
    out.append("Recently modified:")
    for title, w, mod in sorted(rows, key=lambda r: r[2], reverse=True)[:5]:
        out.append("  %-34s %s" % (title[:34], mod[:19]))
    snap = os.path.join(project, "Snapshots")
    if os.path.isdir(snap):
        n = sum(len(fs) for _, _, fs in os.walk(snap))
        out.append("")
        out.append("Snapshots: %d files" % n)
    return "\n".join(out)


def tool_write(args):
    project = os.path.expanduser(args["project"])
    title = args["title"].strip()
    if not title:
        raise ToolError("title required")
    return do_write(project, title, args["text"], args.get("section"))


def tool_update(args):
    project = os.path.expanduser(args["project"])
    return do_update(project, args["doc"], args["text"])


def tool_backup(args):
    project = os.path.expanduser(args["project"])
    detect_format(project)
    return "backup written: %s" % backup_project(project)


# ---------------------------------------------------------------- lint

HUNSPELL_DICS = ("/usr/share/hunspell/en_US-large.dic", "/usr/share/hunspell/en_US.dic")


def hunspell_misses(tokens):
    """Return the set of misspelled tokens; None when no spell checker is available."""
    if not tokens:
        return set()
    dic = None
    for p in HUNSPELL_DICS:
        if os.path.exists(p):
            dic = os.path.basename(p)[:-4]
            break
    if dic is None:
        return None
    try:
        r = subprocess.run(["hunspell", "-l", "-d", dic], input="\n".join(sorted(tokens)),
                           capture_output=True, text=True, timeout=120)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return {w.strip() for w in r.stdout.splitlines() if w.strip()}


def _excerpt(text, pos, width=60):
    a = max(0, pos - width)
    b = min(len(text), pos + width)
    return re.sub(r"\s+", " ", text[a:b]).strip()


def _syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and n > 1 and not w.endswith(("le", "ee")):
        n -= 1
    return max(1, n)


def tool_lint(args):
    project = os.path.expanduser(args["project"])
    extra = {w.lower() for w in (args.get("extra_words") or [])}
    single = args.get("doc")
    if single:
        _fmt, item = resolve_doc(project, single)
        doc_list = [(item_title(item) or "(untitled)",
                     doc_text(project, _fmt, item) or "")]
    else:
        doc_list = []
        for f, _b, it, _d, in_trash in project_docs(project):
            if in_trash or doc_file(project, f, it) is None:
                continue
            doc_list.append((item_title(it) or "(untitled)",
                             doc_text(project, f, it) or ""))
    if not doc_list:
        raise ToolError("no documents to lint")

    freq = {}
    first = {}
    norms = []
    doubled = []
    long_s = []
    quotes = []
    read = []
    for i, (title, text) in enumerate(doc_list):
        norm = text.replace("\u2014", " ").replace("\u2013", " ")
        norm = re.sub(r"[ \t]+", " ", norm)
        norms.append(norm)
        for m in re.finditer(r"\b(\w+)\s+\1\b", norm, re.IGNORECASE):
            doubled.append((title, m.group(0), _excerpt(norm, m.start())))
        sents = [s.strip() for s in re.split(r"\n+|(?<=[.!?])\s+", norm)
                 if len(s.strip().split()) >= 4]
        lens = [len(s.split()) for s in sents]
        med = sorted(lens)[len(lens) // 2] if lens else 0
        for s, ln in zip(sents, lens):
            if ln > 45 or (ln >= 30 and ln > med * 2.5):
                long_s.append((title, ln, s[:100]))
        sa, ca = norm.count("'"), text.count("\u2019")
        sq, cq = norm.count('"'), text.count("\u201c") + text.count("\u201d")
        if (sa and ca) or (sq and cq):
            quotes.append((title, sa, ca, sq, cq))
        words = re.findall(r"[A-Za-z]+(?:[-'\u2019][A-Za-z]+)*", norm)
        if sents and words:
            wl, sl = len(words), len(sents)
            sy = sum(_syllables(w) for w in words)
            re_score = 206.835 - 1.015 * (wl / sl) - 84.6 * (sy / wl)
            fk = 0.39 * (wl / sl) + 11.8 * (sy / wl) - 15.59
            read.append((title, re_score, fk, sl, med))
        for m in re.finditer(r"[A-Za-z]+(?:[-'\u2019][A-Za-z]+)*", norm):
            tok = m.group(0)
            freq[tok] = freq.get(tok, 0) + 1
            if tok not in first:
                first[tok] = (i, m.start())

    out = ["LINT: %s  (%d documents)" % (os.path.basename(project), len(doc_list))]
    miss = hunspell_misses({t for t in freq if "-" not in t})
    if miss is None:
        out.append("\nSPELLING: unavailable (no hunspell + English dictionary found)")
    else:
        typos_l, names_l = [], []
        for w in sorted(miss, key=lambda x: -freq[x]):
            if w.lower() in extra:
                continue
            if w[0].isupper() or freq[w] >= 4:
                names_l.append("%s (\u00d7%d)" % (w, freq[w]))
            else:
                i, pos = first[w]
                typos_l.append("[%s] %s (\u00d7%d): \u201c%s\u201d"
                               % (doc_list[i][0], w, freq[w], _excerpt(norms[i], pos)))
        out.append("\nSPELLING - likely typos: %d" % len(typos_l))
        if typos_l:
            out.extend("  " + t for t in typos_l[:40])
        else:
            out.append("  (none)")
        out.append("\nSPELLING - proper nouns / project terms (pass extra_words to accept): %d" % len(names_l))
        if names_l:
            out.append("  " + ", ".join(names_l[:80]))
        else:
            out.append("  (none)")
    out.append("\nDOUBLED WORDS: %d" % len(doubled))
    if doubled:
        out.extend("  [%s] %s: \u201c%s\u201d" % d for d in doubled[:20])
    else:
        out.append("  (none)")
    out.append("\nLONG SENTENCES: %d" % len(long_s))
    if long_s:
        out.extend("  [%s] (%d words) \u201c%s\u201d" % ls for ls in long_s[:20])
    else:
        out.append("  (none)")
    out.append("\nQUOTE STYLE INCONSISTENCY (straight vs curly mixed in one document): %d" % len(quotes))
    if quotes:
        out.extend("  [%s] apostrophes straight %d / curly %d; quotes straight %d / curly %d"
                   % q for q in quotes[:15])
    else:
        out.append("  (none)")
    out.append("\nREADABILITY (Flesch reading ease / Flesch-Kincaid grade):")
    for title, re_score, fk, sl, med in read:
        out.append("  %-32s RE %5.1f  FK %4.1f  %3d sentences, median %d words"
                   % (title[:32], re_score, fk, sl, med))
    if len(read) >= 3:
        fks = sorted(r[2] for r in read)
        medfk = fks[len(fks) // 2]
        for title, re_score, fk, sl, med in read:
            if abs(fk - medfk) > 2.0:
                out.append("  OUTLIER: %s (FK %.1f vs project median %.1f)" % (title, fk, medfk))
    return "\n".join(out)


def project_docs(project, include_trash=False):
    """Yield (fmt, binder, item, depth, in_trash) for every item."""

    fmt, binder = load_binder(project)
    for root_item in binder.findall("BinderItem"):
        for item, depth, in_trash in iter_items(root_item):
            if in_trash and not include_trash:
                continue
            yield fmt, binder, item, depth, in_trash


TOOLS = [
    {
        "name": "scriv_scan",
        "description": "Find Scrivener projects (.scriv bundles) under a directory, with format and last-modified date.",
        "inputSchema": {"type": "object", "properties": {
            "root": {"type": "string", "description": "Directory to search (default ~/Documents)"},
            "limit": {"type": "integer", "description": "Max results (default 40)"}},
            "required": []},
        "handler": tool_scan,
    },
    {
        "name": "scriv_list",
        "description": "List a Scrivener project's binder tree: every document and folder with type and word count.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"}},
            "required": ["project"]},
        "handler": tool_list,
    },
    {
        "name": "scriv_read",
        "description": "Read one document's full text. Identify it by numeric ID (1.x beta), UUID prefix, exact title, or unique title substring.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"},
            "doc": {"type": "string", "description": "Document ID, UUID, or title"}},
            "required": ["project", "doc"]},
        "handler": tool_read,
    },
    {
        "name": "scriv_read_all",
        "description": "Read every document's text in binder order, with headers. Truncates at max_words with a list of what was skipped.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"},
            "max_words": {"type": "integer", "description": "Total word cap (default 60000)"}},
            "required": ["project"]},
        "handler": tool_read_all,
    },
    {
        "name": "scriv_search",
        "description": "Case-insensitive text search across all documents, with context excerpts.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"},
            "query": {"type": "string", "description": "Text to find"},
            "limit": {"type": "integer", "description": "Max matches (default 25)"}},
            "required": ["project", "query"]},
        "handler": tool_search,
    },
    {
        "name": "scriv_stats",
        "description": "Writing statistics: totals, per-section word counts, longest documents, recently modified documents, reading time, snapshot count.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"}},
            "required": ["project"]},
        "handler": tool_stats,
    },
    {
        "name": "scriv_write",
        "description": "Create a new document in a project (refuses open projects; zips a backup first). Text supports mini-markdown: '# ' title, '## ' headings, '**bold**'.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"},
            "title": {"type": "string", "description": "Binder title for the new document"},
            "text": {"type": "string", "description": "Document text"},
            "section": {"type": "string", "description": "Container/folder title to write into (default: Draft/Manuscript)"}},
            "required": ["project", "title", "text"]},
        "handler": tool_write,
    },
    {
        "name": "scriv_update",
        "description": "Replace the text of an existing document (refuses open projects; zips a backup first).",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"},
            "doc": {"type": "string", "description": "Document ID, UUID, or title"},
            "text": {"type": "string", "description": "New document text"}},
            "required": ["project", "doc", "text"]},
        "handler": tool_update,
    },
    {
        "name": "scriv_backup",
        "description": "Zip a project into the scrivener-mcp backups directory and return the archive path.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"}},
            "required": ["project"]},
        "handler": tool_backup,
    },
    {
        "name": "scriv_lint",
        "description": "Read-only static lint: spelling via hunspell (with a proper-noun/project-terms section), doubled words, overlong sentences, quote-style inconsistency, and per-document readability (Flesch). Pass extra_words (names, coinages) to suppress them. Run before feedback passes.",
        "inputSchema": {"type": "object", "properties": {
            "project": {"type": "string", "description": "Path to the .scriv project directory"},
            "doc": {"type": "string", "description": "Lint a single document only (ID, UUID, or title)"},
            "extra_words": {"type": "array", "items": {"type": "string"},
                            "description": "Words accepted as correct (names, invented terms)"}},
            "required": ["project"]},
        "handler": tool_lint,
    },
]
TOOL_INDEX = {t["name"]: t for t in TOOLS}


# ---------------------------------------------------------------- MCP server

def handle_request(msg):
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {
            "tools": [{"name": t["name"], "description": t["description"],
                       "inputSchema": t["inputSchema"]} for t in TOOLS]}}
    if method == "tools/call":
        name = params.get("name")
        tool = TOOL_INDEX.get(name)
        if tool is None:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602,
                                                              "message": "unknown tool: %s" % name}}
        try:
            text = tool["handler"](params.get("arguments") or {})
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text", "text": text}]}}
        except ToolError as e:
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text", "text": "error: %s" % e}], "isError": True}}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": req_id, "result": {
                "content": [{"type": "text", "text": "internal error: %s" % e}], "isError": True}}
    if req_id is not None:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601,
                                                           "message": "method not found: %s" % method}}
    return None


def serve():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_request(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


def cli(argv):
    if len(argv) >= 2 and argv[1] in ("--version", "-V"):
        print("%s %s" % (SERVER_NAME, SERVER_VERSION))
        return 0
    if len(argv) < 2:
        print("usage: scrivener_mcp.py <tool> '<json-args>'  |  (no args = MCP stdio server)")
        print("tools: " + ", ".join(sorted(TOOL_INDEX)))
        return 1
    tool = TOOL_INDEX.get(argv[1])
    if tool is None:
        print("unknown tool: %s" % argv[1])
        return 1
    args = json.loads(argv[2]) if len(argv) > 2 else {}
    try:
        print(tool["handler"](args))
        return 0
    except ToolError as e:
        print("error: %s" % e)
        return 1


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] not in ("--serve",):
        sys.exit(cli(sys.argv))
    serve()
