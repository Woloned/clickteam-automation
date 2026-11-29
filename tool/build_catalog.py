"""Build a local command catalog from Fusion and optional supplemental catalog files."""
import argparse, json, re, os, glob

parser = argparse.ArgumentParser(description='Generate data/catalog.json from Clickteam Fusion resources.')
parser.add_argument('fusion', help='Clickteam Fusion installation directory containing mmf2u.exe')
parser.add_argument('automation', nargs='?', help='Optional directory containing supplemental catalog files')
args = parser.parse_args()

editor = os.path.join(args.fusion, 'mmf2u.exe')
if not os.path.isfile(editor):
    parser.error('mmf2u.exe was not found in %s' % args.fusion)

import res, mfxscan

FUSION = args.fusion
AUTO = args.automation
S, _, _ = res.strings(editor)

def norm_template(v):
    """'21%s of %s %s' -> '%0 of %o %1'; keeps %0-style strings."""
    if v is None: return None
    m = re.match(r'^(\d)(\d)(.*)$', v, re.S)
    if m and '%s' in v or (m and not re.search(r'%\d|%o', v)):
        d1, d2, body = int(m.group(1)), int(m.group(2)), m.group(3)
        n = body.count('%s')
        nparams = n - (1 if d1 else 0)
        order = list(range(nparams))
        if d2 == 2 and nparams >= 2: order = [1, 0] + list(range(2, nparams))
        out = []; parts = body.split('%s'); k = 0
        for i, p in enumerate(parts):
            out.append(p)
            if i < len(parts) - 1:
                if d1 and i == d1 - 1: out.append('%o')
                else: out.append('%' + str(order[k])); k += 1
        return ''.join(out).strip()
    return v.strip()

cat = {}
def put(kind, sect, num, **kw):
    d = cat.setdefault(kind, {'c': {}, 'a': {}, 'e': {}})[sect]
    cur = d.setdefault(str(num), {})
    for k, v in kw.items():
        if v is not None and k not in cur: cur[k] = v

# ---- built-in conditions & actions by string-table base
BASES = {'Special': 7200, 'Sound': 7410, 'Storyboard': 8250, 'Timer': 26800, 'Mouse': 5270,
         'Player': 5399, 'Object': 25900, 'Active': 5409, 'String': 5385, 'Counter': 5210}
RANGES = {'Object': (-79, 79), 'Active': (80, 99), 'String': (80, 99), 'Counter': (80, 99)}
for kind, base in BASES.items():
    lo, hi = RANGES.get(kind, (-60, 60))
    for num in range(lo, hi + 1):
        t = S.get(base + num)
        if not t: continue
        if kind in ('Active', 'String', 'Counter') and num < 0: continue
        put(kind, 'c' if num < 0 else 'a', num, t=norm_template(t))
# Counter conditions & ext-style specific conditions for built-ins
for num in (-81, -82, -83):
    t = S.get(5370 + num)
    if t: put('Counter', 'c', num, t=norm_template(t))
# ---- Supplemental catalogs
for fn in (['NativeCatalog.json', 'ReviewedCatalog.json', 'ExtensionCatalog.json'] if AUTO else []):
    p = os.path.join(AUTO, fn)
    if not os.path.exists(p): continue
    for x in json.load(open(p, encoding='utf-8-sig')):
        sect = {'Condition': 'c', 'Action': 'a', 'Expression': 'e'}[x['Kind']]
        kind = x['Object']
        if sect == 'e':
            put(kind, 'e', 80 + x['Code'] if kind in ('Ini', 'Array') else x['Code'], n=x['Text'])
            continue
        t = norm_template(x['Text'])
        num = x['Code']
        if kind in ('Ini', 'Array') and fn == 'ExtensionCatalog.json':
            num = 80 + num if sect == 'a' else -(80 + num)
        put(kind, sect, num, t=t, p=x.get('Parameters'))
# ---- expressions of built-ins
def ename(s):
    if s is None: return None
    return s
EXPR = {'Special': (25000, range(0, 80)), 'Sound': (7745, range(0, 13)), 'Storyboard': (5541, range(0, 20)),
        'Timer': (26900, range(0, 6)), 'Mouse': (5504, range(0, 3)), 'Player': (5577, range(0, 5)),
        'Object': (6050, range(0, 50)), 'Active': (5550, range(80, 84)), 'String': (5530, range(80, 85)),
        'Counter': (5432, range(80, 85))}
for kind, (base, rng) in EXPR.items():
    for num in rng:
        t = S.get(base + num)
        if t and len(t) < 40: put(kind, 'e', num, n=t)
# ---- extensions
EXTDIR = os.path.join(FUSION, 'Extensions')
files = {}
for p in glob.glob(os.path.join(EXTDIR, '*.mfx')) + glob.glob(os.path.join(EXTDIR, 'Unicode', '*.mfx')):
    files[os.path.basename(p).lower()] = p   # Unicode overrides
ext_files = {}
for p in sorted(files.values()):
    try:
        r = mfxscan.scan(p)
    except Exception as e:
        print('skip', p, e); continue
    base = os.path.basename(p)
    info = {'c': {}, 'a': {}, 'e': {}}
    if 'edif' in r:
        try:
            js = json.loads(r['edif'].get('102', '{}'))
            lang = next(v for k, v in js.items() if isinstance(v, dict) and 'Actions' in v)
            for sect, key in (('a', 'Actions'), ('c', 'Conditions'), ('e', 'Expressions')):
                PT = {'integer': 22, 'float': 22, 'text': 45, 'filename': 45, 'file': 45, 'object': 1, 'position': 16, 'create': 9}
                for i, x in enumerate(lang.get(key, [])):
                    num = 80 + i if sect != 'c' else -(80 + i)
                    ps = [PT.get(str(p[0]).lower()) for p in x.get('Parameters', [])]
                    if sect == 'e': info['e'][str(num)] = {'n': x['Title']}
                    elif None in ps: info[sect][str(num)] = {'t': x['Title'].strip()}
                    else: info[sect][str(num)] = {'t': x['Title'].strip(), 'p': ps}
        except Exception as e:
            print('edif fail', base, e)
    else:
        S2 = r['strings']
        # classic kc*: 28000+code conditions, 28200+ actions, 28400+ expressions
        for k, v in S2.items():
            if 28000 <= k < 28200: info['c'].setdefault(str(-(80 + k - 28000)), {'t': norm_template(v)})
            elif 28200 <= k < 28400: info['a'].setdefault(str(80 + k - 28200), {'t': norm_template(v)})
        for k, v in S2.items():
            if 28400 <= k < 28600 and v.endswith('('): info['e'].setdefault(str(80 + k - 28400), {'n': v})
        for pos, run in r['tables']:
            if len(run) < 2 and '%' not in run[0]['text']: continue
            texts = [e['text'] for e in run]
            is_expr = sum(t.endswith('(') or t.endswith('$') for t in texts) > len(texts) / 2
            is_cond = not is_expr and (any(e['flags'] & 0x220 for e in run) or sum('%o' in t or re.match(r'^1\d', t) is not None for t in texts) > len(texts) / 2)
            for e in run:
                if is_expr: info['e'][str(80 + e['code'])] = {'n': e['text'], 'p': e['types'], 'str': bool(e['flags'] & 1), 'dbl': bool(e['flags'] & 2)}
                elif is_cond: info['c'][str(-(80 + e['code']))] = {'t': norm_template(e['text']), 'p': e['types'], 'f': e['flags']}
                else: info['a'][str(80 + e['code'])] = {'t': norm_template(e['text']), 'p': e['types']}
    if any(info.values()): ext_files[base.lower()] = info
out = {'builtin': cat, 'ext_files': ext_files}
catalog_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'catalog.json')
with open(catalog_path, 'w', encoding='utf-8') as output:
    json.dump(out, output, ensure_ascii=False, indent=0, sort_keys=True)
print('Catalog written to', catalog_path)
print('builtin kinds', {k: tuple(len(v[s]) for s in 'cae') for k, v in cat.items()})
print('ext files', {k: tuple(len(v[s]) for s in 'cae') for k, v in ext_files.items()})
