"""Frame events <-> events.txt (whole frame), with comments, groups, child events and reuse of original bytes."""
import struct, re, difflib
import cfevents as C

GROUP, ENDGROUP, CHILDEND, COMMENT = -10, -11, -42, -9


def ev_kind(E):
    c = [a for a in E['aces'] if a['cond']]
    if c and c[0]['ot'] == -1 and c[0]['num'] in (GROUP, ENDGROUP, CHILDEND, COMMENT): return c[0]['num']
    return 0


def is_noaction(a):
    return (not a['cond']) and a['ot'] == -1 and a['num'] == 0 and not a['params'] and a['oi'] == 0 and not a['f1'] and not a['f2']


class FrameText:
    def __init__(self, app, frame, cat):
        self.fr = C.Frame(app, frame, cat)
        self.ac = C.AceCodec(self.fr)
        self.frame = frame
        secs = dict(frame['events']['sections'])
        self.rems = dict((h, s) for h, s in secs.get('Rems', []))
        self.font = self._default_font()

    def _default_font(self):
        import collections
        c = collections.Counter()
        for b in self.fr.events_list():
            E = C.parse_event(b)
            if ev_kind(E) == COMMENT:
                d = E['aces'][0]['params'][0][1] if E['aces'][0]['params'] else b''
                if len(d) == 176: c[fontnorm(d[:92])] += 1
        return c.most_common(1)[0][0] if c else None

    # ------------------------------------------------ prediction of header flags
    @staticmethod
    def predict(kinds_levels, i, state):
        pass

    def walk(self, events, xors=None):
        """predicted header flags from the structure (groups, children). With xors, also sets E['flags']."""
        groups = []; child = []; out = []
        for idx, E in enumerate(events):
            k = ev_kind(E); L = E['level']
            while child and L <= child[-1]: child.pop()
            pf = 0
            if groups: pf |= 0x2000
            if groups and groups[-1] & 0x4000: pf |= 0x4000
            if child: pf |= 0x8000
            nxt = events[idx + 1] if idx + 1 < len(events) else None
            if nxt is not None and nxt['level'] > L and k not in (GROUP,): pf |= 0x40
            out.append(pf)
            if xors is not None: E['flags'] = pf ^ xors[idx]
            if k == GROUP: groups.append(E['flags'])
            if k == ENDGROUP and groups: groups.pop()
            if pf & 0x40: child.append(L)
        return out

    # ------------------------------------------------ export
    def export_event(self, E, pf, b):
        ind = '  ' * max(E['level'], 0)
        k = ev_kind(E)
        meta = []
        x = E['flags'] ^ pf
        if x & 0x4000: meta.append('off')
        if x & ~0x4000: meta.append('^%04x' % (x & ~0x4000))
        lines = []
        acts = [a for a in E['aces'] if not a['cond']]
        implicit = len(acts) == 1 and is_noaction(acts[0])
        conds = [a for a in E['aces'] if a['cond']]
        if k == COMMENT and len(conds) == 1 and implicit and len(conds[0]['params']) == 1:
            d = conds[0]['params'][0][1]
            if len(d) == 176 and not d[96:].strip(b'\0') and conds[0]['f1'] == self.fr.learned['f1'].get('Special|-9', 0):
                h = struct.unpack_from('<i', d, 92)[0]
                if h in self.rems:
                    text = self.rems[h][0]
                    nl = text.count('\r\n') + 1
                    if E['restr'] != 16 * nl: meta.append('h=%d' % E['restr'])
                    if fontnorm(d[:92]) != fontnorm(self.font): meta.append('font=' + fontnorm(d[:92]).hex())
                    tl = text.split('\r\n')
                    if '\r' in text.replace('\r\n', '') or '\n' in text.replace('\r\n', ''): tl = None
                    if tl is not None:
                        for j, t in enumerate(tl):
                            lines.append(ind + ('// ' + t if t else '//'))
                        if meta: lines[0] += '  ;; ' + ' '.join(meta)
                        return lines
        if k == GROUP and E['restr'] != 32: meta.append('h=%d' % E['restr'])
        elif k not in (GROUP, COMMENT) and E['restr'] != 0: meta.append('h=%d' % E['restr'])
        elif k == COMMENT: meta.append('h=%d' % E['restr'])
        first = True
        for a in conds:
            t = self.ac.show(a)
            if t is None: t = raw_ace(a)
            lines.append(ind + ('* ' if first else '+ ') + t); first = False
        if not conds: lines.append(ind + '* (no conditions)')
        if not implicit:
            for a in acts:
                t = self.ac.show(a)
                if t is None: t = raw_ace(a)
                lines.append(ind + '- ' + t)
        if meta: lines[0] += '  ;; ' + ' '.join(meta)
        return lines

    def export(self):
        evs = [C.parse_event(b) for b in self.fr.events_list()]
        pfs = self.walk(evs)
        blocks = [self.export_event(E, pf, b) for E, pf, b in zip(evs, pfs, self.fr.events_list())]
        return blocks

    def export_text(self):
        return '\n\n'.join('\n'.join(b) for b in self.export()) + '\n'

    # ------------------------------------------------ import
    def parse_block(self, lines, rems_new):
        """lines of one event -> (E without flags prediction, meta dict)"""
        first = lines[0]
        level = (len(first) - len(first.lstrip(' '))) // 2
        meta = {}
        body = [l.lstrip(' ') for l in lines]
        body = [l if l.startswith('//') else l.rstrip() for l in body]
        m = re.search(r'  ;; (.*)$', body[0])
        if m:
            body[0] = body[0][:m.start()]
            for tok in m.group(1).split():
                k, _, v = tok.partition('=')
                if tok.startswith('^'): meta['x'] = meta.get('x', 0) | int(tok[1:], 16); continue
                if tok == 'off': meta['x'] = meta.get('x', 0) | 0x4000; continue
                else: meta[k] = v
        aces = []
        if body[0].startswith('//'):
            text = '\r\n'.join(l[3:] if l.startswith('// ') else l[2:] for l in body)
            if not all(l.startswith('//') for l in body): raise C.CFError('comment block mixes // and other lines')
            h = rems_new(text)
            font = bytes.fromhex(meta['font']) if 'font' in meta else self.font
            if font is None: raise C.CFError('no default comment font in this frame; copy one with ;; font=...')
            d = font + struct.pack('<i', h) + b'\0' * 80
            aces.append(dict(cond=True, ot=-1, num=COMMENT, oi=0, oil=0, f1=self.fr.learned['f1'].get('Special|-9', 0), f2=0, dt=0, cid=0, params=[[37, d]]))
            restr = int(meta['h']) if 'h' in meta else 16 * len(body)
        else:
            for l in body:
                mk, t = l[:2], l[2:]
                if mk in ('* ', '+ '):
                    if t == '(no conditions)': continue
                    aces.append(parse_raw(t, True) if t.startswith('#raw ') else self.ac.parse(t, True))
                elif mk == '- ':
                    aces.append(parse_raw(t, False) if t.startswith('#raw ') else self.ac.parse(t, False))
                else:
                    raise C.CFError('a line must start with *, +, - or //: ' + l)
            k = aces[0]['num'] if aces and aces[0]['cond'] and aces[0]['ot'] == -1 else 0
            restr = int(meta['h']) if 'h' in meta else (32 if k == GROUP else 0)
        if not any(not a['cond'] for a in aces):
            aces.append(dict(cond=False, ot=-1, num=0, oi=0, oil=0, f1=0, f2=0, dt=0, cid=0, params=[]))
        return dict(flags=0, restr=restr, level=level, ident=0, undo=0, aces=aces), meta.get('x', 0)

    def import_text(self, text, strict=True):
        """events.txt -> (list of event bytes, new Rems list). Unchanged events keep their exact original bytes."""
        blocks = split_blocks(text)
        # groups defined in this text can be named in Activate/Deactivate group before their definition
        self.fr._explicit_groups = {}
        for m in re.finditer(r'Group \{"((?:[^"]|"")*)"(?: id (\d+))?', text):
            nm = m.group(1).replace('""', '"')
            if m.group(2): self.fr._explicit_groups[int(m.group(2))] = nm
        for m in re.finditer(r'Group \{"((?:[^"]|"")*)"(?: id (\d+))?', text):
            nm = m.group(1).replace('""', '"')
            if not m.group(2) and nm not in self.fr.group_names().values(): self.fr.new_group_id(nm)
        old_blocks = ['\n'.join(b) for b in self.export()]
        old_bytes = self.fr.events_list()
        new_keys = ['\n'.join(b) for b in blocks]
        sm = difflib.SequenceMatcher(None, old_blocks, new_keys, autojunk=False)
        reuse = {}
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == 'equal':
                for k in range(i2 - i1): reuse[j1 + k] = i1 + k
        rems = [list(x) for x in dict(self.frame['events']['sections']).get('Rems', [])]
        used = {h for h, _ in rems}
        def rems_new(t):
            for h, s in rems:
                if s[0] == t: return h
            h = max(used | {0}) + 1; used.add(h); rems.append([h, [t, 0x8000]]); return h
        old_evs = [C.parse_event(b) for b in old_bytes]
        old_pf = self.walk(old_evs) if old_evs else []
        evs = []; xors = []; origin = []
        for j, bl in enumerate(blocks):
            if j in reuse:
                o = reuse[j]
                evs.append(old_evs[o]); xors.append(old_evs[o]['flags'] ^ old_pf[o]); origin.append(o)
            else:
                try:
                    E, x = self.parse_block(bl, rems_new)
                except C.CFError as e:
                    raise C.CFError('event %d (line "%s"): %s' % (j + 1, bl[0].strip()[:80], e))
                evs.append(E); xors.append(x); origin.append(None)
        pfs = self.walk(evs, xors)
        out = []
        for i, (E, x, pf, o) in enumerate(zip(evs, xors, pfs, origin)):
            flags = E['flags']
            if o is not None:
                b = old_bytes[o]
                out.append(b[:4] + struct.pack('<HhhHH', flags, E['restr'], E['level'], i + 1, i) + b[14:])
                continue
            E['flags'] = flags; E['ident'] = i + 1; E['undo'] = i
            out.append(C.build_event(E))
        return out, rems


def fontnorm(f):
    if f is None or len(f) != 92: return f
    face = f[18:82]
    for i in range(0, 64, 2):
        if face[i:i + 2] == b'\0\0':
            face = face[:i] + b'\0' * (64 - i); break
    return f[:18] + face + f[82:]


def raw_ace(a):
    return '#raw %d %d %d %d %d %d %d %d %s' % (a['ot'], a['num'], a['oi'], a['oil'], a['f1'], a['f2'], a['dt'], a['cid'],
                                             ' '.join('%d:%s' % (c, d.hex()) for c, d in a['params']) or '-')


def parse_raw(t, cond):
    parts = t.split()
    ot, num, oi, oil, f1, f2, dt, cid = map(int, parts[1:9])
    params = []
    if parts[9] != '-':
        for p in parts[9:]:
            c, h = p.split(':'); params.append([int(c), bytes.fromhex(h)])
    return dict(cond=cond, ot=ot, num=num, oi=oi, oil=oil, f1=f1, f2=f2, dt=dt, cid=cid, params=params)


def split_blocks(text):
    blocks = []; cur = []
    for ln in text.splitlines():
        if ln.lstrip().startswith('#!'): continue   # file header lines
        if not ln.strip():
            if cur: blocks.append(cur); cur = []
            continue
        cur.append(ln.rstrip('\r\n'))
    if cur: blocks.append(cur)
    return blocks
