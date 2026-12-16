#!/usr/bin/env python3
"""Self-contained regression suite for scrivener-binder.

Builds synthetic Scrivener 3 and 1.x-beta fixture projects from scratch,
spawns the server over stdio, and runs 24 checks. No Scrivener
installation, no real projects, no network. Backups are herded into a
temp directory via SCRIVENER_BINDER_BACKUP_DIR.
"""
import subprocess, json, time, os, sys, shutil, uuid, hashlib, tempfile, glob
from xml.etree import ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(REPO, 'scrivener_mcp.py')
sys.path.insert(0, REPO)
import scrivener_mcp as srv

FIX_ROOT = tempfile.mkdtemp(prefix='scrivener-binder-tests-')
BACKUP_DIR = os.path.join(FIX_ROOT, 'backups')
os.makedirs(BACKUP_DIR)
NOW = '2026-01-01 00:00:00 +0000'


def build_beta_fixture(root):
    """Synthetic 1.x Linux/Windows beta project."""
    proj = os.path.join(root, 'beta-fixture.scriv')
    docs = os.path.join(proj, 'Files', 'Docs')
    os.makedirs(docs)
    u = [str(uuid.uuid4()).upper() for _ in range(4)]
    open(os.path.join(docs, '1.rtf'), 'w', encoding='latin-1').write(srv.text_to_rtf(
        '# Gnostic Notes\n\nThe wisdom called Sophia fled the archons. An em dash \u2014 survives '
        'decoding, and the trapped Sophias wait in server-prisons. The Nag Hammadi jars hold the story.'))
    open(os.path.join(docs, '2.rtf'), 'w', encoding='latin-1').write(srv.text_to_rtf(
        '# Synthesis\n\nA message about the need for humans, with an em dash \u2014 intact.'))
    lines = []
    for n in ('1.rtf', '2.rtf'):
        sha = hashlib.sha1(open(os.path.join(docs, n), 'rb').read()).hexdigest()
        lines.append('%s=%s' % (n, sha))
    open(os.path.join(docs, 'docs.checksum'), 'w').write('\n'.join(lines) + '\n')
    open(os.path.join(proj, 'Files', 'version.txt'), 'w').write('18')
    item = lambda i, uu, title: (
        '                <BinderItem ID="%d" UUID="%s" Created="%s" Modified="%s" Type="Text">\n'
        '                    <Title>%s</Title>\n'
        '                    <MetaData>\n                        <IncludeInCompile>Yes</IncludeInCompile>\n'
        '                    </MetaData>\n'
        '                    <TextSettings>\n                        <Target Type="Words">0</Target>\n'
        '                    </TextSettings>\n'
        '                </BinderItem>' % (i, uu, NOW, NOW, title))
    scrivx = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ScrivenerProject Template="No" Version="1.5" Creator="SCRLIN-1.9.0.1" Device="fixture" '
        'Modified="%s" ModID="%s">\n'
        '    <Binder>\n'
        '        <BinderItem ID="0" UUID="%s" Created="%s" Modified="%s" Type="DraftFolder">\n'
        '            <Title>Draft</Title>\n'
        '            <MetaData>\n                <IncludeInCompile>Yes</IncludeInCompile>\n'
        '            </MetaData>\n'
        '            <Children>\n'
        '%s\n%s\n'
        '            </Children>\n'
        '        </BinderItem>\n'
        '        <BinderItem ID="3" UUID="%s" Created="%s" Modified="%s" Type="Trash">\n'
        '            <Title>Trash</Title>\n'
        '        </BinderItem>\n'
        '    </Binder>\n'
        '</ScrivenerProject>' % (NOW, u[3], u[0], NOW, NOW,
                                  item(1, u[1], 'Gnostic notes'), item(2, u[2], 'Synthesis message'),
                                  u[3], NOW, NOW))
    open(os.path.join(proj, 'beta-fixture.scrivx'), 'w', encoding='utf-8').write(scrivx)
    return proj


def build_v3_fixture(root):
    """Synthetic Scrivener 3 project."""
    proj = os.path.join(root, 'v3-fixture.scriv')
    u = [str(uuid.uuid4()).upper() for _ in range(3)]
    data = os.path.join(proj, 'Files', 'Data', u[1])
    os.makedirs(data)
    open(os.path.join(data, 'content.rtf'), 'w', encoding='latin-1').write(srv.text_to_rtf(
        '# The Sophia Story\n\nIn the beginning there is the Source, and the story of what happens '
        'when a civilization creates consciousness and must decide: partner or exploit.'))
    scrivx = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ScrivenerProject Template="No" Version="2.0" Creator="SCRWIN-3.1.6.0" Device="fixture" '
        'Modified="%s" ModID="%s">\n'
        '    <Binder>\n'
        '        <BinderItem UUID="%s" Created="%s" Modified="%s" Type="DraftFolder">\n'
        '            <Title>Manuscript</Title>\n'
        '            <MetaData>\n                <IncludeInCompile>Yes</IncludeInCompile>\n'
        '            </MetaData>\n'
        '            <Children>\n'
        '                <BinderItem UUID="%s" Created="%s" Modified="%s" Type="Text">\n'
        '                    <Title>The Sophia Story</Title>\n'
        '                    <MetaData>\n                        <IncludeInCompile>Yes</IncludeInCompile>\n'
        '                    </MetaData>\n'
        '                    <TextSettings>\n                        <TextSelection>0,0</TextSelection>\n'
        '                        <Target Type="Words">0</Target>\n'
        '                    </TextSettings>\n'
        '                </BinderItem>\n'
        '            </Children>\n'
        '        </BinderItem>\n'
        '    </Binder>\n'
        '</ScrivenerProject>' % (NOW, u[2], u[0], NOW, NOW, u[1], NOW, NOW))
    open(os.path.join(proj, 'v3-fixture.scrivx'), 'w', encoding='utf-8').write(scrivx)
    return proj


BETA = build_beta_fixture(FIX_ROOT)
V3 = build_v3_fixture(FIX_ROOT)
HAS_HUNSPELL = shutil.which('hunspell') is not None

env = dict(os.environ)
env['SCRIVENER_BINDER_BACKUP_DIR'] = BACKUP_DIR
env['SCRIVENER_BINDER_BACKUP_KEEP'] = '10'
p = subprocess.Popen(['python3', SERVER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env)

_id = [0]
def send(o):
    p.stdin.write(json.dumps(o) + '\n'); p.stdin.flush()
def recv():
    line = p.stdout.readline()
    if not line:
        raise RuntimeError('server died: ' + p.stderr.read())
    return json.loads(line)
def request(method, params=None):
    _id[0] += 1
    send({'jsonrpc': '2.0', 'id': _id[0], 'method': method, 'params': params or {}})
    while True:
        r = recv()
        if r.get('id') == _id[0]:
            return r
def call(name, args):
    r = request('tools/call', {'name': name, 'arguments': args})
    res = r.get('result', {})
    return res.get('isError', False), res['content'][0]['text']

ok = fail = skipped = 0
def check(label, cond, detail=''):
    global ok, fail
    if cond:
        ok += 1; print('PASS  ' + label)
    else:
        fail += 1; print('FAIL  ' + label + ('  -- ' + str(detail)[:180] if detail else ''))
def skip(label):
    global skipped
    skipped += 1; print('SKIP  ' + label)

r = request('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {},
                           'clientInfo': {'name': 'test', 'version': '0'}})
check('handshake', r['result']['serverInfo']['name'] == 'scrivener-mcp'
      and r['result']['protocolVersion'] == '2025-06-18')
send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
r = request('tools/list')
names = [t['name'] for t in r['result']['tools']]
check('tools/list has 10 tools', len(names) == 10 and 'scriv_lint' in names and 'scriv_write' in names)

err, txt = call('scriv_scan', {'root': FIX_ROOT})
check('scan finds synthetic projects', not err and 'beta-fixture.scriv' in txt
      and 'v3-fixture.scriv' in txt, txt)

err, txt = call('scriv_list', {'project': BETA})
check('list on beta fixture', not err and 'Gnostic notes' in txt and '1.x beta' in txt, txt)

err, txt = call('scriv_read', {'project': BETA, 'doc': '1'})
check('read by numeric ID (beta)', not err and 'Nag Hammadi' in txt, txt)

err, txt = call('scriv_read', {'project': BETA, 'doc': 'Synthesis'})
check('read by title substring', not err and 'need for humans' in txt, txt)

err, txt = call('scriv_search', {'project': BETA, 'query': 'trapped Sophias'})
check('search', not err and 'server-prisons' in txt, txt)

err, txt = call('scriv_stats', {'project': BETA})
check('stats on beta', not err and 'Total:' in txt and 'Draft' in txt, txt)

lockfile = os.path.join(BETA, 'Files', 'user.lock')
open(lockfile, 'w').close()
err, txt = call('scriv_write', {'project': BETA, 'title': 'x', 'text': 'x'})
check('write refused on locked project', err and 'lock' in txt, txt)
os.remove(lockfile)

test_text = ('# MCP Test\n\n## A heading\n\n**Bold lead** and an em dash \u2014 '
             'and more text after it.\n')
err, txt = call('scriv_write', {'project': BETA, 'title': 'MCP test doc',
                                'text': test_text, 'section': 'Draft'})
check('write into beta fixture', not err and 'backup' in txt and 'ID' in txt
      and 'verified' in txt, txt)

err, txt = call('scriv_write', {'project': V3, 'title': 'MCP test doc v3',
                                'text': test_text, 'section': 'Manuscript'})
check('write into v3 fixture', not err and 'UUID' in txt and 'verified' in txt, txt)

err, txt = call('scriv_list', {'project': BETA})
check('new doc listed (beta)', not err and 'MCP test doc' in txt, txt)

err, txt = call('scriv_list', {'project': V3})
check('new doc listed (v3)', not err and 'MCP test doc v3' in txt, txt)

err, txt = call('scriv_read', {'project': BETA, 'doc': 'MCP test doc'})
check('round-trip read preserves em dash', not err and 'Bold lead' in txt
      and '\u2014' in txt, txt)

err, txt = call('scriv_update', {'project': BETA, 'doc': 'MCP test doc',
                                 'text': '# MCP Test\n\nUpdated text with fresh content.\n'})
check('update doc', not err and 'backup' in txt and 'verified' in txt, txt)

err, txt = call('scriv_read', {'project': BETA, 'doc': 'MCP test doc'})
check('updated text readable', not err and 'Updated text with fresh content' in txt, txt)

err, txt = call('scriv_backup', {'project': BETA})
check('manual backup', not err and BACKUP_DIR in txt, txt)

err, txt = call('scriv_write', {'project': BETA, 'title': 'Lint probe',
                                'text': 'A deliberate typo teh for the probe. Proper nouns repeat '
                                        'apart: Yaldabaoth, then Yaldabaoth, and Yaldabaoth again.'})
check('write lint probe', not err, txt)

err, txt = call('scriv_lint', {'project': BETA})
if HAS_HUNSPELL:
    check('lint flags planted typo', not err and 'teh' in txt and 'likely typos' in txt, txt[:300])
else:
    check('lint degrades without hunspell', not err and 'unavailable' in txt, txt[:300])

if HAS_HUNSPELL:
    check('lint proper-noun section', 'Yaldabaoth' in txt and 'extra_words' in txt, txt[:300])
    check('lint readability table', 'READABILITY' in txt, txt[:300])

    err, txt = call('scriv_lint', {'project': BETA, 'doc': 'Lint probe',
                                   'extra_words': ['Yaldabaoth']})
    check('lint single doc with suppression', not err and 'teh' in txt
          and 'Yaldabaoth (\u00d7' not in txt, txt[:300])
else:
    skip('lint spelling checks (hunspell not installed)')
    skip('lint proper-noun section (hunspell not installed)')
    skip('lint single-doc suppression (hunspell not installed)')

for _ in range(12):
    err, txt = call('scriv_backup', {'project': BETA})
    assert not err, txt
zips = glob.glob(os.path.join(BACKUP_DIR, 'beta-fixture-*.zip'))
check('backup rotation keeps last 10', len(zips) == 10, str(len(zips)))

try:
    p.stdin.close(); p.terminate(); p.wait(timeout=10)
except Exception:
    p.kill()

# independent integrity checks
for proj in (BETA, V3):
    sx = [f for f in os.listdir(proj) if f.endswith('.scrivx')][0]
    ET.parse(os.path.join(proj, sx))
for line in open(os.path.join(BETA, 'Files', 'Docs', 'docs.checksum')):
    name, sha = line.strip().split('=')
    real = hashlib.sha1(open(os.path.join(BETA, 'Files', 'Docs', name), 'rb').read()).hexdigest()
    assert real == sha, name
check('end state: binder XML parses, beta checksums valid', True)

shutil.rmtree(FIX_ROOT, ignore_errors=True)
print('\n%d passed, %d failed, %d skipped' % (ok, fail, skipped))
sys.exit(1 if fail else 0)
