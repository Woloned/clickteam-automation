"""Clickteam Fusion 2.5 events <-> readable text.

Text format (one event):
    * first condition
    + more conditions                (NOT before the text negates it)
    - Object : action
Nesting level = 2 spaces before the marker. Parameters are in {braces}.
Raw fallbacks keep every byte: {#code hex*len}, @tok(ot,num,hex), #c-12 / #a5 for unnamed commands.
"""
import struct, json, re, os, collections

HERE = os.path.dirname(os.path.abspath(__file__))
SYSKIND = {-1: 'Special', -2: 'Sound', -3: 'Storyboard', -4: 'Timer', -5: 'Create', -6: 'Mouse', -7: 'Player'}
SYSOT = {v: k for k, v in SYSKIND.items()}
BUILTIN_TYPES = {2: 'Active', 3: 'String', 4: 'Question', 5: 'Score', 6: 'Lives', 7: 'Counter', 8: 'RTF', 9: 'SubApp'}
EXPR_PARAMS = {15, 22, 23, 27, 28, 45, 46, 52, 53, 54, 59, 62}
COMPARE = ['=', '<>', '<=', '<', '>=', '>']
OPS = {2: '+', 4: '-', 6: '*', 8: '/', 10: 'mod', 12: '^', 14: 'and', 16: 'or', 18: 'xor'}
OPS_REV = {v: k for k, v in OPS.items()}
IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


class CFError(Exception):
    pass


# ------------------------------------------------------------------ binary event model
def parse_event(b):
    size, nc, na, flags, restr, rcpt, ident, undo = struct.unpack_from('<hBBHhhHH', b, 0)
    if -size != len(b): raise CFError('event size mismatch')
    p = 14; aces = []
    for i in range(nc + na):
        sz = struct.unpack_from('<H', b, p)[0]
        cond = i < nc
        ot, num, oi, oil, f1, f2, npar, dt = struct.unpack_from('<hhHhBBBB', b, p + 2)
        q = p + (16 if cond else 14)
        cid = struct.unpack_from('<H', b, p + 14)[0] if cond else 0
        params = []
        for _ in range(npar):
            psz, code = struct.unpack_from('<Hh', b, q)
            params.append([code, bytes(b[q + 4:q + psz])]); q += psz
        if q != p + sz: raise CFError('ace size mismatch')
        aces.append(dict(cond=cond, ot=ot, num=num, oi=oi, oil=oil, f1=f1, f2=f2, dt=dt, cid=cid, params=params))
        p += sz
    if p != len(b): raise CFError('event tail')
    return dict(flags=flags, restr=restr, level=rcpt, ident=ident, undo=undo, aces=aces)


def build_event(E):
    body = bytearray()
    conds = [a for a in E['aces'] if a['cond']]; acts = [a for a in E['aces'] if not a['cond']]
    for a in conds + acts:
        pb = bytearray()
        for code, data in a['params']:
            pb += struct.pack('<Hh', 4 + len(data), code) + data
        hl = 16 if a['cond'] else 14
        hdr = struct.pack('<HhhHhBBBB', hl + len(pb), a['ot'], a['num'], a['oi'], a.get('oil', 0), a['f1'], a['f2'],
                          len(a['params']), a.get('dt', 0))
        if a['cond']: hdr += struct.pack('<H', a.get('cid', 0))
        body += hdr + pb
    hdr = struct.pack('<hBBHhhHH', -(14 + len(body)), len(conds), len(acts), E['flags'], E['restr'], E['level'],
                      E['ident'], E['undo'])
    return bytes(hdr + body)


def split_expr(d):
    comp = struct.unpack_from('<h', d, 0)[0]; p = 2; out = []
    while True:
        if p + 4 > len(d): raise CFError('expression without terminator')
        ot, num = struct.unpack_from('<hh', d, p)
        if ot == 0 and num == 0:
            return comp, out, d[p + 4:]
        sz = struct.unpack_from('<H', d, p + 4)[0]
        if sz < 6: raise CFError('bad token')
        out.append((ot, num, bytes(d[p + 6:p + sz]))); p += sz


def join_expr(comp, toks, pad):
    b = bytearray(struct.pack('<h', comp))
    for ot, num, data in toks:
        b += struct.pack('<hhH', ot, num, 6 + len(data)) + data
    return bytes(b) + b'\0\0\0\0' + b'\0' * pad


def norm_expr(d):
    """Zero the bytes Fusion leaves uninitialised inside expressions (object list index, global token head)."""
    try: comp, toks, tail = split_expr(d)
    except (CFError, struct.error): return d
    out = []
    for ot, num, data in toks:
        if ot >= 2 and len(data) >= 4: data = data[:2] + b'\0\0' + data[4:]
        elif ot == -1 and num in (24, 50) and len(data) == 6: data = b'\0' * 4 + data[4:]
        out.append((ot, num, data))
    return join_expr(comp, out, len(tail)) if not tail.strip(b'\0') else d


def group_hash(name):
    """Return the name checksum for a group with no password."""
    return (32767 * len(name) + 14649 - sum(ord(c) for c in name)) & 0xffffffff


def norm_group(d):
    if len(d) not in (200, 202): return d
    nm = d[4:196].decode('utf-16-le', 'replace'); z = nm.find('\0')
    if z < 0: return d
    return d[:4 + 2 * z] + b'\0' * (192 - 2 * z) + d[196:]


def norm_comment(d):
    """Comment parameter: the font face keeps junk after its terminating zero, bytes 92..96 = handle into Rems."""
    if len(d) != 176: return d
    face = d[18:82]
    for i in range(0, 64, 2):
        if face[i:i + 2] == b'\0\0':
            face = face[:i] + b'\0' * (64 - i); break
    return d[:18] + face + d[82:92] + b'\0' * 4 + d[96:]


def norm_params(params):
    return [[c, norm_expr(bytes(d)) if c in EXPR_PARAMS else norm_group(bytes(d)) if c == 38 else
             norm_comment(bytes(d)) if c == 37 else bytes(d)] for c, d in params]


def norm_event(b):
    E = parse_event(b)
    for a in E['aces']: a['params'] = norm_params(a['params'])
    return build_event(E)


# ------------------------------------------------------------------ catalog
class Catalog:
    def __init__(self, path=None):
        if path is None:
            path = os.path.join(HERE, 'data', 'catalog.json')
            if not os.path.isfile(path):
                raise FileNotFoundError(
                    'Local command catalog is missing. Run python tool/build_catalog.py "path/to/Fusion" '
                    'after installing requirements-dev.txt. See README.md for setup.'
                )
        with open(path, encoding='utf-8') as catalog:
            js = json.load(catalog)
        self.builtin = js['builtin']
        self.ext_files = js['ext_files']
        learned = os.path.join(HERE, 'data', 'learned.json')
        self.learned = json.load(open(learned, encoding='utf-8')) if os.path.exists(learned) else {}

    def section(self, kind, sect):
        if kind is None: return {}
        if kind.startswith('ext:'):
            f = self.ext_files.get(kind[4:].lower(), {})
            return f.get(sect, {})
        return self.builtin.get(kind, {}).get(sect, {})


def tmpl_name(t):
    """'X Left(' -> ('XLeft', True)"""
    args = t.endswith('(')
    n = t[:-1] if args else t
    n = re.sub(r'[^A-Za-z0-9_$]', '', n)
    return n, args


# ------------------------------------------------------------------ frame context
class Frame:
    """Names and kinds of everything the events of one frame refer to."""
    def __init__(self, app, frame, cat):
        self.cat = cat; self.app = app; self.frame = frame
        secs = dict(frame['events']['sections'])
        self.evob = {e['handle']: e for e in secs.get('EvOb', [])}
        self.by_name = {e['name'][0]: e for e in self.evob.values()}
        self.items = {o['handle']: o for o in frame['objects']}
        self.rems = {h: s[0] for h, s in secs.get('Rems', [])}
        self.ext_kind = app_ext_kinds(app)
        self.learned = cat.learned

    def globals(self):
        if getattr(self, '_glob', None) is None:
            import mfa as _m
            g = _m.find_globals(self.app) if 'head' in self.app else None
            self._glob = ([v[0][0] for v in g['values']], [v[0][0] for v in g['strings']]) if g else ([], [])
        return self._glob

    def gref(self, idx, strings):
        names = self.globals()[1 if strings else 0]
        base = 'GlobalStr' if strings else 'Global'
        nm = names[idx] if 0 <= idx < len(names) else ''
        if nm and IDENT.match(nm) and names.index(nm) == idx: return base + '.' + nm
        return base + '[%d]' % idx

    def gindex(self, text):
        m = re.match(r'^(GlobalStr|Global)(?:\[(-?\d+)\]|\.([A-Za-z_][A-Za-z0-9_]*))$', text.strip())
        if not m: raise CFError('global value expected: ' + text)
        strings = m.group(1) == 'GlobalStr'
        if m.group(2) is not None: return strings, int(m.group(2))
        names = self.globals()[1 if strings else 0]
        if m.group(3) not in names: raise CFError('unknown %s %s' % ('global string' if strings else 'global value', m.group(3)))
        return strings, names.index(m.group(3))

    def group_names(self):
        if getattr(self, '_groups', None) is None:
            g = {}
            for b in self.events_list():
                try: E = parse_event(b)
                except CFError: continue
                for a in E['aces']:
                    if a['cond'] and a['ot'] == -1 and a['num'] == -10 and a['params'] and a['params'][0][0] == 38:
                        d = a['params'][0][1]
                        gid = struct.unpack_from('<H', d, 2)[0]
                        g[gid] = d[4:196].decode('utf-16-le', 'replace').split('\0')[0]
            self._groups = g
        return self._groups

    def events_list(self):
        return dict(self.frame['events']['sections']).get('Evts', [])

    def all_group_names(self):
        """existing groups + groups defined in the text being imported (see FrameText.import_text)"""
        g = dict(self.group_names())
        for gid, nm in getattr(self, '_explicit_groups', {}).items(): g[gid] = nm
        for nm, gid in getattr(self, '_newgroups', {}).items(): g[gid] = nm
        return g

    def new_group_id(self, name):
        """same id for the same new name within one import"""
        if not hasattr(self, '_newgroups'): self._newgroups = {}
        if name not in self._newgroups:
            used = set(self.group_names()) | set(self._newgroups.values()) | set(getattr(self, '_explicit_groups', {}))
            self._newgroups[name] = max(used | {0}) + 1
        return self._newgroups[name]

    def name(self, oi):
        e = self.evob.get(oi)
        return e['name'][0] if e else None

    def obj_kinds(self, ot):
        """(common kind, specific kind) for an object type."""
        if ot < 0: return (SYSKIND.get(ot), None)
        spec = BUILTIN_TYPES.get(ot) if ot < 32 else self.ext_kind.get(ot)
        return ('Object', spec)

    def kind_for(self, ot, num, sect):
        if ot < 0: return SYSKIND.get(ot)
        common, spec = self.obj_kinds(ot)
        if sect == 'c': return common if num > -80 else spec
        return common if num < 80 else spec

    def frame_item(self, oi):
        e = self.evob.get(oi)
        if not e or e['otype'] != 1: return None
        return self.items.get(e['item'])

    def flag_names(self, oi):
        o = self.frame_item(oi)
        if not o: return []
        for cid, d in o.get('chunks', []):
            if cid == 57:
                try:
                    import mfa as _m
                    r = _m.R(d); n = r.i32(); out = []
                    for _ in range(n): out.append(r.ustr()[0]); r.p += 8
                    return out
                except Exception: return []
        return []

    def var_names(self, oi, strings=False):
        o = self.frame_item(oi)
        if not o or 'loader' not in o or not isinstance(o['loader'], dict): return []
        vals = o['loader'].get('strings' if strings else 'values') or []
        return [v[0][0] for v in vals]


def app_ext_kinds(app):
    if '_extk' in app: return app['_extk']
    out = {}
    for f in app['frames']:
        for o in f['objects']:
            if o['type'] >= 32 and isinstance(o.get('loader'), dict) and o['loader'].get('ext_type') == -1:
                L = o['loader']
                out[o['type']] = 'ext:' + L['ext_file'][0]
    app['_extk'] = out
    return out


# ------------------------------------------------------------------ helpers for text
def q(s):
    return '"' + s.replace('"', '""') + '"'

def objref(name):
    return name if IDENT.match(name) else '[' + name + ']'

def hexz(data):
    h = data.rstrip(b'\0').hex()
    return h + ('*%d' % len(data) if len(data) * 2 != len(h) else '')

def unhexz(s):
    if '*' in s:
        h, n = s.split('*'); b = bytes.fromhex(h); return b + b'\0' * (int(n) - len(b))
    return bytes.fromhex(s)


# ------------------------------------------------------------------ expressions -> text
class ExprWriter:
    def __init__(self, fr):
        self.fr = fr

    def token(self, ot, num, data, nxt):
        fr = self.fr
        if ot == 0:
            if num in OPS and not data: return ' %s ' % OPS[num]
            return None
        if ot == -1:
            if num == 0 and len(data) == 4: return str(struct.unpack('<i', data)[0])
            if num == 23 and len(data) == 12:
                d, f = struct.unpack('<df', data)
                if struct.pack('<f', d) != data[8:]: return None
                r = repr(d)
                if 'e' not in r and '.' not in r and 'n' not in r: r += '.0'
                if 'inf' in r or 'nan' in r: return None
                return r
            if num == 3:
                try: s = data.decode('utf-16-le')
                except UnicodeDecodeError: return None
                if not s.endswith('\0'): return None
                s = s[:-1]
                if '\0' in s or any(ord(c) < 32 and c not in '\r\n\t' for c in s): return None
                return q(s).replace('\r', '\\r').replace('\n', '\\n').replace('\t', '\\t') if not ('\\r' in s or '\\n' in s or '\\t' in s) else None
            if num == -1 and not data: return '('
            if num == -2 and not data: return ')'
            if num == -3 and not data: return ', '
            if num in (24, 50) and len(data) == 6:
                z, idx = struct.unpack('<ih', data)
                return self.fr.gref(idx, num == 50)
        if ot < 0:
            e = self.fr.cat.section(SYSKIND.get(ot), 'e').get(str(num))
            if not e or data: return None
            n, args = tmpl_name(e['n'])
            if not n: return None
            pre = '' if ot == -1 else SYSKIND[ot] + '.'
            return pre + n + ('(' if args else '')
        # object expression
        if len(data) < 4: return None
        oi, oil = struct.unpack_from('<Hh', data, 0)
        name = fr.name(oi)
        if name is None: return None
        o = objref(name)
        rest = data[4:]
        operand_next = nxt is not None and (nxt[0] not in (0,) and not (nxt[0] == -1 and nxt[1] in (-2, -3)))
        if num in (16, 19) and len(rest) == 2:
            idx = struct.unpack('<h', rest)[0]
            names = fr.var_names(oi, strings=(num == 19))
            nm = names[idx] if 0 <= idx < len(names) else ''
            if nm and IDENT.match(nm) and names.index(nm) == idx and not self.is_expr_name(oi, nm):
                s = o + '.' + ('$' if num == 19 else '') + nm
            else:
                s = o + '.' + ('$' if num == 19 else '') + '[%d]' % idx
            return s + ('(' if operand_next else '')
        if rest: return None
        kind = fr.kind_for(ot, num, 'e')
        e = fr.cat.section(kind, 'e').get(str(num))
        n = tmpl_name(e['n'])[0] if e else ''
        if not n or not IDENT.match(n.replace('$', '_')): n = 'e%d' % num
        return o + '.' + n + ('(' if operand_next else '')

    def is_expr_name(self, oi, nm):
        e = self.fr.evob.get(oi)
        if not e: return False
        for kind in self.fr.obj_kinds(e['itype']):
            for v in self.fr.cat.section(kind, 'e').values():
                if tmpl_name(v['n'])[0] == nm: return True
        return nm.startswith('e') and nm[1:].isdigit()

    def write(self, toks):
        out = []
        for i, (ot, num, data) in enumerate(toks):
            nxt = toks[i + 1] if i + 1 < len(toks) else None
            s = self.token(ot, num, data, nxt)
            if s is None:
                s = '@tok(%d,%d,%s)' % (ot, num, data.hex())
                if ot >= 2 and nxt is not None and nxt[0] != 0 and not (nxt[0] == -1 and nxt[1] in (-2, -3)):
                    s += '('
            out.append(s)
        return ''.join(out).strip()


# ------------------------------------------------------------------ text -> expressions
TOKRE = re.compile(r'''
    (?P<ws>\s+)
  | (?P<raw>@tok\((?P<rot>-?\d+),(?P<rnum>-?\d+),(?P<rhex>[0-9a-fA-F]*)\)(?P<rargs>\()?)
  | (?P<str>"(?:[^"]|"")*")
  | (?P<num>\d+\.\d*(?:[eE][-+]?\d+)?|\d+[eE][-+]?\d+|\d+)
  | (?P<glob>(?:GlobalStr|Global)(?:\[-?\d+\]|\.[A-Za-z_][A-Za-z0-9_]*))
  | (?P<obj>(?:\[(?P<bname>[^\]]+)\]|(?P<iname>[A-Za-z_][A-Za-z0-9_]*))\.(?P<member>\$?\[-?\d+\]|\$?[A-Za-z_][A-Za-z0-9_$]*)(?P<oargs>\()?)
  | (?P<sys>(?:(?P<sysk>Sound|Storyboard|Timer|Mouse|Player|Create)\.)?(?P<sname>[A-Za-z_][A-Za-z0-9_$]*)(?P<sargs>\()?)
  | (?P<op>\+|-|\*|/|\^|\(|\)|,)
''', re.X)


class ExprReader:
    def __init__(self, fr):
        self.fr = fr
        self._sys = {}

    def sysmap(self, kind):
        if kind not in self._sys:
            d = {}
            for num, e in self.fr.cat.section(kind, 'e').items():
                n, args = tmpl_name(e['n'])
                if n and (n, args) not in d: d[(n, args)] = int(num)
            self._sys[kind] = d
        return self._sys[kind]

    def objmap(self, ot):
        key = ('obj', ot)
        if key not in self._sys:
            d = {}
            for kind in self.fr.obj_kinds(ot):
                for num, e in self.fr.cat.section(kind, 'e').items():
                    n = tmpl_name(e['n'])[0]
                    if n and n not in d: d[n] = int(num)
            self._sys[key] = d
        return self._sys[key]

    def read(self, text):
        toks = []; pos = 0; operand = True; n = len(text); self._neg = False
        while pos < n:
            m = TOKRE.match(text, pos)
            if not m: raise CFError('cannot read expression at: ' + text[pos:pos + 30])
            pos = m.end(); g = m.lastgroup
            if g == 'ws': continue
            if g == 'raw':
                toks.append((int(m['rot']), int(m['rnum']), bytes.fromhex(m['rhex'])))
                operand = bool(m['rargs']) or int(m['rot']) == 0
                continue
            if g == 'str':
                s = m['str'][1:-1].replace('""', '"').replace('\\r', '\r').replace('\\n', '\n').replace('\\t', '\t')
                toks.append((-1, 3, (s + '\0').encode('utf-16-le'))); operand = False; continue
            if g == 'num':
                t = m['num']; neg = getattr(self, '_neg', False); self._neg = False
                if '.' in t or 'e' in t or 'E' in t:
                    d = float(t) * (-1 if neg else 1)
                    toks.append((-1, 23, struct.pack('<df', d, d)))
                else:
                    v = int(t) * (-1 if neg else 1)
                    toks.append((-1, 0, struct.pack('<i', v)))
                operand = False; continue
            if g == 'glob':
                isstr, idx = self.fr.gindex(m['glob'])
                toks.append((-1, 50 if isstr else 24, struct.pack('<ih', 0, idx)))
                operand = False; continue
            if g == 'obj':
                name = m['bname'] if m['bname'] is not None else m['iname']
                if name in ('Sound', 'Storyboard', 'Timer', 'Mouse', 'Player', 'Create') and name not in self.fr.by_name:
                    # system qualified name, re-match as sys
                    m2 = re.match(r'(?P<sysk>\w+)\.(?P<sname>[A-Za-z_][A-Za-z0-9_$]*)(?P<sargs>\()?', text[m.start():])
                    pos = m.start() + m2.end()
                    self._sys_token(toks, m2['sysk'], m2['sname'], bool(m2['sargs']))
                    operand = bool(m2['sargs']); continue
                e = self.fr.by_name.get(name)
                if e is None: raise CFError('unknown object in expression: ' + name)
                ot = e['itype']; oi = e['handle']; mem = m['member']
                head = struct.pack('<Hh', oi, 0)
                isstr = mem.startswith('$')
                bare = mem[1:] if isstr else mem
                if bare.startswith('['):
                    toks.append((ot, 19 if isstr else 16, head + struct.pack('<h', int(bare[1:-1]))))
                else:
                    om = self.objmap(ot)
                    if not isstr and bare in om and bare in self.fr.var_names(oi, strings=False):
                        # Built-in expressions and named alterable values share this syntax.
                        raise CFError('%s.%s: alterable value has the same name as a built-in expression (position etc.) - rename the value' % (name, bare))
                    if not isstr and bare in om:
                        toks.append((ot, om[bare], head))
                    elif re.match(r'^e\d+$', bare) and not isstr:
                        toks.append((ot, int(bare[1:]), head))
                    else:
                        names = self.fr.var_names(oi, strings=isstr)
                        if bare not in names: raise CFError('unknown %s of %s: %s' % ('string' if isstr else 'value/expression', name, bare))
                        toks.append((ot, 19 if isstr else 16, head + struct.pack('<h', names.index(bare))))
                operand = bool(m['oargs']); continue
            if g == 'sys':
                self._sys_token(toks, m['sysk'], m['sname'], bool(m['sargs']))
                operand = bool(m['sargs']); continue
            if g == 'op':
                o = m['op']
                if o == '(':
                    toks.append((-1, -1, b'')); operand = True
                elif o == ')':
                    toks.append((-1, -2, b'')); operand = False
                elif o == ',':
                    toks.append((-1, -3, b'')); operand = True
                elif o == '-' and operand and pos < n and text[pos].isdigit():
                    self._neg = True
                else:
                    toks.append((0, OPS_REV[o], b'')); operand = True
                continue
        return toks

    def _unary_ok(self, toks):
        # a '-' just pushed while an operand was expected => it was unary
        if len(toks) == 1: return True
        prev = toks[-2]
        return prev[0] == 0 or (prev[0] == -1 and prev[1] in (-1, -3)) or self._is_func_open(prev)

    def _is_func_open(self, t):
        return getattr(self, '_last_func', None) is t

    def _sys_token(self, toks, sysk, sname, args):
        if sname in ('mod', 'and', 'or', 'xor') and not args:
            toks.append((0, OPS_REV[sname], b'')); return
        kind = sysk or 'Special'
        mp = self.sysmap(kind)
        if (sname, args) not in mp:
            raise CFError('unknown expression: %s%s%s' % (sysk + '.' if sysk else '', sname, '(' if args else ''))
        t = (SYSOT[kind], mp[(sname, args)], b'')
        toks.append(t)
        if args: self._last_func = t


# ------------------------------------------------------------------ parameters
def default_sig(fr, kind, sect, num):
    s = fr.learned.get('sig', {}).get('%s|%s|%d' % (kind, sect, num))
    if s is None:
        e = fr.cat.section(kind, sect).get(str(num))
        if e and isinstance(e.get('p'), list): s = e['p']
    return s

def default_pad(fr, kind, sect, num, i, code):
    return fr.learned.get('pad', {}).get('%s|%s|%d|%d|%d' % (kind, sect, num, i, code), 0)


class ParamCodec:
    def __init__(self, fr):
        self.fr = fr; self.ew = ExprWriter(fr); self.er = ExprReader(fr)

    # ---- data -> text (None if not representable)
    def show(self, code, data, oi, ctx):
        fr = self.fr
        if code in EXPR_PARAMS:
            try: comp, toks, tail = split_expr(data)
            except (CFError, struct.error): return None
            if tail.strip(b'\0'): return None
            s = self.ew.write(toks)
            if code in (23, 46) or comp != 0:
                if not 0 <= comp < 6: return None
                s = COMPARE[comp] + ' ' + s
            pad = len(tail); dp = default_pad(fr, ctx[0], ctx[1], ctx[2], ctx[3], code)
            if pad != dp: s += ' #pad%d' % pad
            return s
        if code in (50, 61) and len(data) == 6 and data[2:] == b'\0' * 4:
            idx = struct.unpack_from('<h', data)[0]
            names = fr.var_names(oi, strings=(code == 61))
            nm = names[idx] if 0 <= idx < len(names) else ''
            if nm and IDENT.match(nm) and names.index(nm) == idx: return nm
            return '[%d]' % idx
        if code in (49, 58) and len(data) == 6 and data[2:] == b'\0' * 4:
            return fr.gref(struct.unpack_from('<h', data)[0], code == 58)
        if code == 1 and len(data) == 8 and data[6:] == b'\0\0':
            oil, oi2, ot = struct.unpack_from('<hHh', data)
            e = fr.evob.get(oi2)
            if oil == 0 and e: return e['name'][0] + ('' if e['itype'] == ot else ' #t%d' % ot)
            return None
        if code == 38 and len(data) in (200, 202):
            fl, gid = struct.unpack_from('<HH', data)
            nm = data[4:196].decode('utf-16-le', 'replace'); z = nm.find('\0')
            if z < 0 or '"' in nm[:z]: return None
            uid = struct.unpack_from('<I', data, 196)[0]
            if data[200:].strip(b'\0'): return None
            r = '%s id %d' % (q(nm[:z]), gid)
            if fl & 1: r += ' inactive'
            if fl & 2: r += ' closed'
            if fl & ~3: r += ' flags %d' % (fl & ~3)
            if uid != group_hash(nm[:z]): r += ' pwhash %d' % uid
            if len(data) == 200: r += ' #pad0'
            return r
        if code in (10, 57) and len(data) in (34, 68):
            n = struct.unpack_from('<h', data)[0]
            s = data[2:].decode('utf-16-le', 'replace')
            z = s.find('\0')
            if z < 0: z = len(s)
            if data[2 + 2 * z:].strip(b'\0') or (code == 10) != (len(data) == 34): return None
            s = s[:z]
            if '"' in s: return None
            return '%d "%s"' % (n, s) if s else str(n)
        if code in (14, 44, 3, 26, 70) and len(data) == 4:
            v = struct.unpack('<i', data)[0]
            return ('key %d' if code == 14 else '%d') % v
        if code in (25, 29, 32) and len(data) == 6 and data[4:] == b'\0\0':
            v = struct.unpack_from('<I', data)[0]
            if code == 29: return 'dirs ' + ','.join(str(i) for i in range(32) if v >> i & 1) if v else 'dirs none'
            return str(v)
        if code == 2 and len(data) == 10:
            ms, loops, comp = struct.unpack('<iih', data)
            s = '%d ms' % ms
            if loops: s += ' loops %d' % loops
            if comp: s += ' comp %d' % comp
            return s
        if code == 24 and len(data) == 10 and data[4:] == b'\0' * 6:
            v = struct.unpack_from('<I', data)[0]
            return 'RGB(%d,%d,%d)' % (v & 255, v >> 8 & 255, v >> 16 & 255) + ('' if v < 1 << 24 else '#%d' % (v >> 24))
        if code in (6, 35) and len(data) == 134:
            h, fl = struct.unpack_from('<hH', data)
            s = data[4:].decode('utf-16-le', 'replace'); z = s.find('\0')
            if z < 0 or data[4 + 2 * z:].strip(b'\0') or '"' in s[:z]: return None
            r = 'sample "%s" %d' % (s[:z], h)
            if fl: r += ' flags %d' % fl
            return r
        if code == 39 and len(data) in (6, 8):
            p, gid = struct.unpack_from('<ih', data)
            if p != 0 or data[6:].strip(b'\0'): return None
            nm = fr.group_names().get(gid)
            g = q(nm) if nm is not None and list(fr.group_names().values()).count(nm) == 1 else str(gid)
            return 'group %s' % g + (' #pad0' if len(data) == 6 else '')
        if code == 64:
            s = data.decode('utf-16-le', 'replace')
            if not s.endswith('\0') or '\0' in s[:-1] or '"' in s: return None
            return 'effect "%s"' % s[:-1]
        if code == 16 and len(data) == 24 and data[22:] == b'\0\0':
            return self.show_pos(data[:22])
        if code == 9 and len(data) == 32 and data[26:] == b'\0' * 6:
            ident, oi2 = struct.unpack_from('<HH', data, 22)
            nm = fr.name(oi2)
            pos = self.show_pos(data[:22])
            if nm is None or pos is None: return None
            return objref(nm) + ' ' + pos + ' id %d' % ident
        return None

    POSF = ('slope', 'angle', 'dir', 'tp', 'ol')
    def show_pos(self, d):
        par, fl, x, y, sl, an, di, tp, ol, ly = struct.unpack('<hHhhhhihhh', d)
        s = ''
        if par != -1:
            nm = self.fr.name(par)
            if nm is None: return None
            s = 'from ' + objref(nm) + ' '
        s += 'at %d,%d layer %d' % (x, y, ly)
        if fl != 8: s += ' flags %d' % fl
        for k, v in zip(self.POSF, (sl, an, di, tp, ol)):
            if v: s += ' %s %d' % (k, v)
        return s

    def parse_pos(self, text):
        m = re.match(r'^(?:from (\[[^\]]+\]|\S+) )?at (-?\d+),(-?\d+) layer (-?\d+)((?: [a-z]+ -?\d+)*)$', text.strip())
        if not m: raise CFError('position expected: ' + text)
        par = -1
        if m.group(1):
            n = m.group(1)[1:-1] if m.group(1).startswith('[') else m.group(1)
            e = self.fr.by_name.get(n)
            if not e: raise CFError('unknown object ' + n)
            par = e['handle']
        ex = dict(flags=8, slope=0, angle=0, dir=0, tp=0, ol=0)
        kv = m.group(5).split()
        for k, v in zip(kv[::2], kv[1::2]): ex[k] = int(v)
        return struct.pack('<hHhhhhihhh', par, ex['flags'], int(m.group(2)), int(m.group(3)), ex['slope'], ex['angle'],
                           ex['dir'], ex['tp'], ex['ol'], int(m.group(4)))

    # ---- text -> data
    def parse(self, code, text, oi, ctx):
        fr = self.fr
        text = text.strip()
        if code in EXPR_PARAMS:
            pad = default_pad(fr, ctx[0], ctx[1], ctx[2], ctx[3], code)
            m = re.search(r'\s#pad(\d+)$', text)
            if m: pad = int(m.group(1)); text = text[:m.start()]
            comp = 0
            m = re.match(r'^(<>|<=|>=|=|<|>)\s*', text)
            if m: comp = COMPARE.index(m.group(1)); text = text[m.end():]
            toks = self.er.read(text)
            return join_expr(comp, toks, pad)
        if code in (50, 61):
            m = re.match(r'^\[(-?\d+)\]$', text)
            if m: idx = int(m.group(1))
            else:
                names = fr.var_names(oi, strings=(code == 61))
                if text not in names: raise CFError('unknown %s %r' % ('alterable string' if code == 61 else 'alterable value', text))
                idx = names.index(text)
            return struct.pack('<h', idx) + b'\0' * 4
        if code in (49, 58):
            isstr, idx = fr.gindex(text)
            if isstr != (code == 58): raise CFError('wrong kind of global: ' + text)
            return struct.pack('<h', idx) + b'\0' * 4
        if code == 1:
            t = None
            m = re.match(r'^(.*) #t(-?\d+)$', text)
            if m: text, t = m.group(1), int(m.group(2))
            e = fr.by_name.get(unref(text) if text.startswith('[') and text not in fr.by_name else text)
            if not e: raise CFError('unknown object ' + text)
            return struct.pack('<hHh', 0, e['handle'], e['itype'] if t is None else t) + b'\0\0'
        if code == 38:
            m = re.match(r'^"((?:[^"]|"")*)"(?: id (\d+))?((?: inactive| closed| flags \d+| pwhash \d+)*)( #pad0)?$', text)
            if not m: raise CFError('group expected, like {"Name" id 5} or {"Name" id 5 inactive closed}: ' + text)
            name = m.group(1).replace('""', '"')
            nm = name.encode('utf-16-le')
            if len(nm) > 190: raise CFError('group name too long')
            opts = m.group(3)
            fl = (1 if ' inactive' in opts else 0) | (2 if ' closed' in opts else 0)
            mf = re.search(r' flags (\d+)', opts)
            if mf: fl |= int(mf.group(1))
            mp = re.search(r' pwhash (\d+)', opts)
            uid = int(mp.group(1)) if mp else group_hash(name)
            gid = int(m.group(2)) if m.group(2) else fr.new_group_id(name)
            return struct.pack('<HH', fl, gid) + nm + b'\0' * (192 - len(nm)) + \
                struct.pack('<I', uid) + (b'' if m.group(4) else b'\0\0')
        if code in (10, 57):
            m = re.match(r'^(-?\d+)(?: "([^"]*)")?$', text)
            if not m: raise CFError('animation expected, like {12 "Walk"} or {12}: ' + text)
            nm = (m.group(2) or '').encode('utf-16-le')
            size = 34 if code == 10 else 68
            if len(nm) > size - 2: raise CFError("name too long: " + text)
            return struct.pack('<h', int(m.group(1))) + nm + b'\0' * (size - 2 - len(nm))
        if code in (14, 44, 3, 26, 70):
            return struct.pack('<i', int(text.replace('key', '').strip()))
        if code in (25, 29, 32):
            if code == 29:
                body = text[4:].strip()
                v = 0
                if body != 'none':
                    for x in body.split(','): v |= 1 << int(x)
                return struct.pack('<I', v) + b'\0\0'
            return struct.pack('<I', int(text)) + b'\0\0'
        if code == 2:
            m = re.match(r'^(-?\d+) ms(?: loops (-?\d+))?(?: comp (-?\d+))?$', text)
            if not m: raise CFError('time expected: ' + text)
            return struct.pack('<iih', int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
        if code == 24:
            m = re.match(r'^RGB\((\d+),(\d+),(\d+)\)(?:#(\d+))?$', text)
            if not m: raise CFError('colour expected: ' + text)
            v = int(m.group(1)) | int(m.group(2)) << 8 | int(m.group(3)) << 16 | int(m.group(4) or 0) << 24
            return struct.pack('<I', v) + b'\0' * 6
        if code in (6, 35):
            m = re.match(r'^sample "([^"]*)" (-?\d+)(?: flags (\d+))?$', text)
            if not m: raise CFError('sample expected: ' + text)
            s = m.group(1).encode('utf-16-le')
            return struct.pack('<hH', int(m.group(2)), int(m.group(3) or 0)) + s + b'\0' * (130 - len(s))
        if code == 39:
            m = re.match(r'^group (-?\d+|"(?:[^"]|"")*")( #pad0)?$', text)
            if not m: raise CFError('group expected: ' + text)
            g = m.group(1)
            if g.startswith('"'):
                nm = g[1:-1].replace('""', '"')
                ids = [k for k, v in fr.all_group_names().items() if v == nm]
                if len(ids) != 1: raise CFError('unknown or duplicate group name ' + g)
                gid = ids[0]
            else: gid = int(g)
            return struct.pack('<ih', 0, gid) + (b'' if m.group(2) else b'\0\0')
        if code == 64:
            m = re.match(r'^effect "([^"]*)"$', text)
            return (m.group(1) + '\0').encode('utf-16-le')
        if code == 16:
            return self.parse_pos(text) + b'\0\0'
        if code == 9:
            m = re.match(r'^(\[[^\]]+\]|\S+) (.*) id (\d+)$', text)
            if not m: raise CFError('create parameter expected: ' + text)
            n = m.group(1)[1:-1] if m.group(1).startswith('[') else m.group(1)
            e = fr.by_name.get(n)
            if not e: raise CFError('unknown object ' + n)
            return self.parse_pos(m.group(2)) + struct.pack('<HH', int(m.group(3)), e['handle']) + b'\0' * 6
        raise CFError('no reader for parameter type %d' % code)


# ------------------------------------------------------------------ split a line into literal text and {params}
def split_braces(s):
    """'Set {Health} to {X + 1}' -> (['Set ', ' to ', ''], ['Health', 'X + 1'])"""
    lits = []; params = []; cur = []; i = 0; n = len(s)
    while i < n:
        c = s[i]
        if c == '{':
            depth = 1; j = i + 1; instr = False
            while j < n:
                cj = s[j]
                if instr:
                    if cj == '"':
                        if j + 1 < n and s[j + 1] == '"': j += 2; continue
                        instr = False
                elif cj == '"': instr = True
                elif cj == '{': depth += 1
                elif cj == '}':
                    depth -= 1
                    if depth == 0: break
                j += 1
            if j >= n: raise CFError('unclosed { in: ' + s)
            lits.append(''.join(cur)); cur = []
            params.append(s[i + 1:j]); i = j + 1
        else:
            cur.append(c); i += 1
    lits.append(''.join(cur))
    return lits, params


# ------------------------------------------------------------------ ACE <-> line
OVERRIDES = {
    ('Special', 'a', 0): 'No action',
    ('Timer', 'c', -8): 'Every %0 (%1)',
    ('Create', 'a', 0): 'Create %0',
    ('Special', 'c', -42): 'End of child events',
    ('Special', 'c', -10): 'Group %0',
    ('Special', 'c', -11): 'End group',
    ('Special', 'c', -9): 'Comment %0',
    ('Active', 'a', 81): 'Bring to front (Active)',
    ('Active', 'a', 82): 'Bring to back (Active)',
    ('Object', 'a', 34): 'Spread value %1 in %0 (%2)',
    ('Sound', 'c', -2): 'Channel %0 is not playing',
    ('Mouse', 'c', -8): 'Repeat while mouse button %0 is pressed',
    ('Mouse', 'c', -1): 'Upon pressing key %0',
    ('Timer', 'c', -7): 'Timer equals %0 (%1)',
    ('ext:Key.mfx', 'c', -80): '%o: Is key number %0 down?',
    ('ext:Key.mfx', 'c', -81): '%o: Is key %0 down?',
    ('ext:Key.mfx', 'c', -82): '%o: Is key %0 down? (key)',
    ('ext:Key.mfx', 'c', -83): '%o On key number %0 pressed',
    ('ext:Key.mfx', 'c', -84): '%o On key %0 pressed',
    ('ext:Key.mfx', 'c', -85): '%o On key %0 pressed (key)',
}
FLAG_ACES = {('Object', 'c', -24), ('Object', 'c', -25), ('Object', 'a', 35), ('Object', 'a', 36), ('Object', 'a', 37)}
OBJREF = r'(?:\[[^\]]+\]|[A-Za-z_][A-Za-z0-9_]*)'
VARREF = r'(?:\$?\[-?\d+\]|\$?[A-Za-z_][A-Za-z0-9_]*)'
FORMS = [
    # (kind, sect, num, sig, pattern-name)
    ('Object', 'c', -27, (50, 23), 'cmpvar'),
    ('Object', 'c', -36, (61, 46), 'cmpstr'),
    ('Object', 'a', 31, (50, 22), 'set'),
    ('Object', 'a', 32, (50, 22), 'add'),
    ('Object', 'a', 33, (50, 22), 'sub'),
    ('Object', 'a', 49, (61, 45), 'setstr'),
    ('Special', 'a', 3, (49, 22), 'gset'),
    ('Special', 'a', 5, (49, 22), 'gadd'),
    ('Special', 'a', 4, (49, 22), 'gsub'),
    ('Special', 'c', -8, (49, 23), 'gcmp'),
    ('Special', 'c', -3, (22, 23), 'cmp'),
    ('Special', 'a', 19, (58, 45), 'gsetstr'),
]
FORM_OP = {'set': '=', 'add': '+=', 'sub': '-=', 'setstr': '=', 'gset': '=', 'gadd': '+=', 'gsub': '-='}


def unref(s):
    return s[1:-1] if s.startswith('[') else s


class AceCodec:
    def __init__(self, fr):
        self.fr = fr; self.pc = ParamCodec(fr)
        self._rev = {}

    def template(self, kind, sect, num):
        o = OVERRIDES.get((kind, sect, num))
        if o: return o
        e = self.fr.cat.section(kind, sect).get(str(num))
        return e.get('t') if e else None

    # ---------------- show
    def show(self, a):
        if a['ot'] >= 0 and a['ot'] < 2: return None
        for how in ('form', 'template', 'explicit'):
            try:
                t = self._show(a, how)
            except (CFError, struct.error, UnicodeDecodeError):
                t = None
            if t is None: continue
            try:
                b = self.parse(t, a['cond'])
            except CFError:
                continue
            if self.same(a, b): return t
        return None

    @staticmethod
    def same(a, b):
        return all(a[k] == b[k] for k in ('ot', 'num', 'oi', 'oil', 'f1', 'f2', 'dt', 'cid')) and \
            norm_params(a['params']) == norm_params(b['params'])

    def _show(self, a, how):
        fr = self.fr
        sect = 'c' if a['cond'] else 'a'
        ot, num = a['ot'], a['num']
        kind = fr.kind_for(ot, num, sect)
        if ot >= 2:
            oname = fr.name(a['oi'])
            if oname is None: return None
        else:
            if a['oi'] != 0: return None
            oname = SYSKIND.get(ot)
            if oname is None: return None
        sig = tuple(c for c, _ in a['params'])
        neg = 'NOT ' if a['f2'] & 1 else ''
        if how == 'form':
            for k, s_, n_, sg, name in FORMS:
                if (k, s_, n_, sg) == (kind, sect, num, sig): break
            else:
                return None
            p = [self.pc.show(c, d, a['oi'], (kind, sect, num, i)) for i, (c, d) in enumerate(a['params'])]
            if any(x is None for x in p): return None
            if name in ('cmpvar', 'set', 'add', 'sub'):
                var = p[0]
                if name == 'cmpvar': return neg + objref(oname) + '.' + var + ' ' + p[1]
                return objref(oname) + '.' + var + ' ' + FORM_OP[name] + ' ' + p[1]
            if name in ('cmpstr', 'setstr'):
                var = '$' + p[0]
                if name == 'cmpstr': return neg + objref(oname) + '.' + var + ' ' + p[1]
                return objref(oname) + '.' + var + ' = ' + p[1]
            if name in ('gset', 'gadd', 'gsub'): return p[0] + ' ' + FORM_OP[name] + ' ' + p[1]
            if name == 'gsetstr': return p[0] + ' = ' + p[1]
            if name == 'gcmp': return neg + p[0] + ' ' + p[1]
            if name == 'cmp': return neg + 'Compare: ' + p[0] + ' ' + p[1]
            return None
        dsig = default_sig(fr, kind, sect, num)
        ptext = []
        for i, (code, data) in enumerate(a['params']):
            t = self.pc.show(code, data, a['oi'], (kind, sect, num, i))
            if how == 'template' and i == 0 and t is not None and (kind, sect, num) in FLAG_ACES and re.match(r'^\d+$', t):
                fl = fr.flag_names(a['oi']); k = int(t)
                if 0 <= k < len(fl) and fl[k] and IDENT.match(fl[k]) and fl.index(fl[k]) == k: t = fl[k]
            if t is None: t = '#%d %s' % (code, hexz(data))
            elif dsig is None or i >= len(dsig) or dsig[i] != code: t = '#%d: %s' % (code, t)
            ptext.append('{' + t + '}')
        extra = ''
        if dsig is not None and len(sig) < len(dsig): extra = ' #n%d' % len(sig)
        if how == 'template':
            t = self.template(kind, sect, num)
            if t is None or not self._template_ok(t, len(ptext)): return None
            body = re.sub(r'%(\d)', lambda m: ptext[int(m.group(1))], t)
            if '%o' in body:
                return neg + body.replace('%o', oname) + extra
            if a['cond'] and ot < 0 and self._sys_cond_unique(t):
                return neg + body + extra
            return neg + oname + ' : ' + body + extra
        return neg + oname + ' : #%s%d' % (sect, num) + ''.join(' ' + p for p in ptext)

    def _template_ok(self, t, n):
        found = set(int(x) for x in re.findall(r'%(\d)', t))
        return found == set(range(n)) and '{' not in t and '}' not in t and t.count('%o') <= 1 and \
            len(re.findall(r'%\d', t)) == n and not t.startswith('NOT ') and not t.startswith('#')

    def _sys_cond_unique(self, t):
        if 'syscond' not in self._rev:
            c = collections.Counter()
            for k in SYSKIND.values():
                for num, v in self.fr.cat.section(k, 'c').items():
                    c[self._skel(self.template(k, 'c', int(num)) or '')[0]] += 1
            self._rev['syscond'] = c
        return self._rev['syscond'][self._skel(t)[0]] == 1

    @staticmethod
    def _skel(t):
        """template -> (skeleton with \\x01 for params, [param order])"""
        order = [int(x) for x in re.findall(r'%(\d)', t)]
        return re.sub(r'%\d', '\x01', t), order

    # ---------------- parse
    def lookup(self):
        """(kind, sect) -> {skeleton: [(num, order)]}"""
        if 'lookup' not in self._rev:
            d = collections.defaultdict(lambda: collections.defaultdict(list))
            kinds = list(SYSKIND.values()) + ['Object'] + list(BUILTIN_TYPES.values()) + sorted(set(self.fr.ext_kind.values()))
            for k in kinds:
                for sect in 'ca':
                    nums = set(int(n) for n in self.fr.cat.section(k, sect)) | {n for (kk, ss, n) in OVERRIDES if kk == k and ss == sect}
                    for num in nums:
                        t = self.template(k, sect, num)
                        if not t: continue
                        n = len(set(re.findall(r'%(\d)', t)))
                        if not self._template_ok(t, n): continue
                        sk, order = self._skel(t)
                        d[(k, sect)][sk].append((num, order))
            self._rev['lookup'] = d
        return self._rev['lookup']

    def parse(self, text, cond):
        r = self._parse_form(text, cond)
        if r is not None: return r
        return self._parse_generic(text, cond)

    def _obj(self, ref):
        n = unref(ref)
        e = self.fr.by_name.get(n)
        if e is None: raise CFError('unknown object ' + n)
        return e

    def _mk(self, cond, ot, num, oi, params, neg=False):
        fr = self.fr; sect = 'c' if cond else 'a'
        kind = fr.kind_for(ot, num, sect)
        pdata = []
        for i, (code, txt) in enumerate(params):
            pdata.append([code, self.pc.parse(code, txt, oi, (kind, sect, num, i))])
        f1 = fr.learned.get('f1', {}).get('%s|%d' % (kind, num), 0) if cond else 0
        return dict(cond=cond, ot=ot, num=num, oi=oi, oil=0, f1=f1, f2=1 if neg else 0, dt=0, cid=0, params=pdata)

    def _parse_form(self, text, cond):
        t = text.strip(); neg = False
        if cond and t.startswith('NOT '): neg = True; t = t[4:]
        if '{' in t: return None
        if cond:
            m = re.match(r'^Compare: (.*?)\s*(<>|<=|>=|=|<|>)\s(.*)$', t)
            if m and self._balanced(m.group(1)):
                return self._mk(True, -1, -3, 0, [(22, m.group(1)), (23, m.group(2) + ' ' + m.group(3))], neg)
            m = re.match(r'^(Global(?:\[-?\d+\]|\.[A-Za-z_]\w*))\s(<>|<=|>=|=|<|>)\s(.*)$', t)
            if m: return self._mk(True, -1, -8, 0, [(49, m.group(1)), (23, m.group(2) + ' ' + m.group(3))], neg)
            m = re.match(r'^(' + OBJREF + r')\.(' + VARREF + r')\s(<>|<=|>=|=|<|>)\s(.*)$', t)
            if m:
                e = self._obj(m.group(1)); v = m.group(2)
                if v.startswith('$'):
                    return self._mk(True, e['itype'], -36, e['handle'], [(61, v[1:]), (46, m.group(3) + ' ' + m.group(4))], neg)
                return self._mk(True, e['itype'], -27, e['handle'], [(50, v), (23, m.group(3) + ' ' + m.group(4))], neg)
            return None
        m = re.match(r'^(GlobalStr(?:\[-?\d+\]|\.[A-Za-z_]\w*))\s=\s(.*)$', t)
        if m: return self._mk(False, -1, 19, 0, [(58, m.group(1)), (45, m.group(2))])
        m = re.match(r'^(Global(?:\[-?\d+\]|\.[A-Za-z_]\w*))\s(=|\+=|-=)\s(.*)$', t)
        if m:
            num = {'=': 3, '+=': 5, '-=': 4}[m.group(2)]
            return self._mk(False, -1, num, 0, [(49, m.group(1)), (22, m.group(3))])
        m = re.match(r'^(' + OBJREF + r')\.(' + VARREF + r')\s(=|\+=|-=)\s(.*)$', t)
        if m:
            e = self._obj(m.group(1)); v = m.group(2); op = m.group(3)
            if v.startswith('$'):
                if op != '=': raise CFError('only = works for alterable strings: ' + text)
                return self._mk(False, e['itype'], 49, e['handle'], [(61, v[1:]), (45, m.group(4))])
            num = {'=': 31, '+=': 32, '-=': 33}[op]
            return self._mk(False, e['itype'], num, e['handle'], [(50, v), (22, m.group(4))])
        return None

    @staticmethod
    def _balanced(s):
        d = 0; instr = False
        for c in s:
            if c == '"': instr = not instr
            elif not instr:
                if c == '(': d += 1
                elif c == ')': d -= 1
        return d == 0 and not instr

    def _parse_generic(self, text, cond):
        fr = self.fr
        sect = 'c' if cond else 'a'
        text = text.strip()
        neg = False
        if cond and text.startswith('NOT '): neg = True; text = text[4:]
        m = re.search(r'\s#n(\d+)$', text)
        if m: text = text[:m.start()]
        lits, params = split_braces(text)
        skel = '\x01'.join(lits)
        LK = self.lookup()
        cands = []
        # "Obj : rest"
        for k in [i.start() for i in re.finditer(' : ', skel)]:
            oname, rest = skel[:k], skel[k + 3:]
            ot, oi = self._resolve(oname)
            if ot is None: continue
            r = re.match(r'^#([ca])(-?\d+)((?: \x01)*)$', rest)
            if r:
                if r.group(1) != sect: raise CFError('#%s used in a wrong place' % r.group(1))
                cands.append((ot, oi, int(r.group(2)), list(range(len(params))))); continue
            for kind in self._kinds(ot):
                for num, order in LK.get((kind, sect), {}).get(rest, []):
                    if fr.kind_for(ot, num, sect) == kind: cands.append((ot, oi, num, order))
        if not cands:
            # %o replaced by the object name
            for name, e in fr.by_name.items():
                start = 0
                while True:
                    k = skel.find(name, start)
                    if k < 0: break
                    t = skel[:k] + '%o' + skel[k + len(name):]
                    for kind in self._kinds(e['itype']):
                        for num, order in LK.get((kind, sect), {}).get(t, []):
                            if fr.kind_for(e['itype'], num, sect) == kind: cands.append((e['itype'], e['handle'], num, order))
                    start = k + 1
            if cond:
                for kname in SYSKIND.values():
                    for num, order in LK.get((kname, 'c'), {}).get(skel, []):
                        cands.append((SYSOT[kname], 0, num, order))
        uniq = []
        for c in cands:
            if c not in uniq: uniq.append(c)
        if len(uniq) != 1:
            raise CFError(('ambiguous: ' if uniq else 'unknown command: ') + text)
        ot, oi, num, order = uniq[0]
        if len(order) != len(params): raise CFError('wrong number of parameters: ' + text)
        # order[i] = parameter index shown at position i
        byidx = [None] * len(params)
        for pos, idx in enumerate(order): byidx[idx] = params[pos]
        kind = fr.kind_for(ot, num, sect)
        dsig = default_sig(fr, kind, sect, num) or []
        pdata = []
        for i, p in enumerate(byidx):
            p = p.strip()
            m = re.match(r'^#(-?\d+)(:?)\s*(.*)$', p, re.S)
            if m and not m.group(2):
                pdata.append([int(m.group(1)), unhexz(m.group(3).strip())]); continue
            if m and m.group(2):
                code = int(m.group(1)); p = m.group(3)
            else:
                if i >= len(dsig): raise CFError('parameter %d of "%s" needs its type: {#code: ...}' % (i, text))
                code = dsig[i]
            if i == 0 and (kind, sect, num) in FLAG_ACES and IDENT.match(p):
                fl = fr.flag_names(oi)
                if p in fl: p = str(fl.index(p))
            pdata.append([code, self.pc.parse(code, p, oi, (kind, sect, num, i))])
        f1 = fr.learned.get('f1', {}).get('%s|%d' % (kind, num), 0) if cond else 0
        return dict(cond=cond, ot=ot, num=num, oi=oi, oil=0, f1=f1, f2=1 if neg else 0, dt=0, cid=0, params=pdata)

    def _resolve(self, oname):
        if oname in self.fr.by_name:
            e = self.fr.by_name[oname]; return e['itype'], e['handle']
        if oname in SYSOT: return SYSOT[oname], 0
        return None, None

    def _kinds(self, ot):
        if ot < 0: return [SYSKIND[ot]]
        return [k for k in self.fr.obj_kinds(ot) if k]


# ------------------------------------------------------------------ events <-> text
class EventCodec:
    def __init__(self, fr):
        self.fr = fr; self.ac = AceCodec(fr)

    def show(self, b):
        E = parse_event(b)
        lines = []
        ind = '  ' * max(E['level'], 0)
        meta = ' ;;%04x/%d/%d' % (E['flags'], E['restr'], E['level'])
        first_c = True
        for a in E['aces']:
            t = self.ac.show(a)
            if t is None or '\n' in t:
                t = self.raw_ace(a)
            if a['cond']:
                lines.append(ind + ('* ' if first_c else '+ ') + t + (meta if first_c else ''))
                first_c = False
            else:
                if first_c:
                    lines.append(ind + '* (no conditions)' + meta); first_c = False
                lines.append(ind + '- ' + t)
        return lines

    def raw_ace(self, a):
        return '#raw %d %d %d %d %d %d %d %d %s' % (a['ot'], a['num'], a['oi'], a['oil'], a['f1'], a['f2'], a['dt'], a['cid'],
                                                 ' '.join('%d:%s' % (c, d.hex()) for c, d in a['params']) or '-')

    def parse_raw(self, t, cond):
        parts = t.split()
        ot, num, oi, oil, f1, f2, dt, cid = map(int, parts[1:9])
        params = []
        if parts[9] != '-':
            for p in parts[9:]:
                c, h = p.split(':'); params.append([int(c), bytes.fromhex(h)])
        return dict(cond=cond, ot=ot, num=num, oi=oi, oil=oil, f1=f1, f2=f2, dt=dt, cid=cid, params=params)

    def parse(self, lines, ident=0):
        E = None; aces = []
        for ln in lines:
            s = ln.strip()
            if not s: continue
            meta = None
            mm = re.search(r' ;;([0-9a-f]{4})/(-?\d+)/(-?\d+)$', s)
            if mm: meta = mm; s = s[:mm.start()]
            marker, t = s[:2], s[2:]
            if marker == '* ':
                level = (len(ln) - len(ln.lstrip(' '))) // 2
                E = dict(flags=0x2000, restr=0, level=level, ident=ident, undo=max(ident - 1, 0))
                if meta: E.update(flags=int(meta.group(1), 16), restr=int(meta.group(2)), level=int(meta.group(3)))
                if t == '(no conditions)': continue
                aces.append(self.parse_raw(t, True) if t.startswith('#raw ') else self.ac.parse(t, True))
            elif marker == '+ ':
                aces.append(self.parse_raw(t, True) if t.startswith('#raw ') else self.ac.parse(t, True))
            elif marker == '- ':
                aces.append(self.parse_raw(t, False) if t.startswith('#raw ') else self.ac.parse(t, False))
            else:
                raise CFError('line must start with *, + or -: ' + ln)
        E['aces'] = aces
        return build_event(E)
