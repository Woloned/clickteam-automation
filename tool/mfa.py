"""Prototype MFA (Clickteam Fusion 2.5 project) reader/writer.

Frames, objects, instances and events are parsed into Python structures and
written back from those structures. Everything before the frame table (banks,
app settings) is kept as raw bytes for now.
"""
import struct, sys, json, hashlib


class R:
    def __init__(self, b, p=0):
        self.b, self.p = b, p
    def u8(self):
        v = self.b[self.p]; self.p += 1; return v
    def i16(self):
        v = struct.unpack_from('<h', self.b, self.p)[0]; self.p += 2; return v
    def u16(self):
        v = struct.unpack_from('<H', self.b, self.p)[0]; self.p += 2; return v
    def i32(self):
        v = struct.unpack_from('<i', self.b, self.p)[0]; self.p += 4; return v
    def u32(self):
        v = struct.unpack_from('<I', self.b, self.p)[0]; self.p += 4; return v
    def f32(self):
        v = struct.unpack_from('<f', self.b, self.p)[0]; self.p += 4; return v
    def raw(self, n):
        if n < 0 or self.p + n > len(self.b):
            raise ValueError(f'bad length {n} at {self.p}')
        v = bytes(self.b[self.p:self.p + n]); self.p += n; return v
    def ustr(self):
        n = self.i16(); chk = self.u16()
        if chk & 0x8000:
            s = self.raw(n * 2).decode('utf-16-le')
        else:
            s = self.raw(n).decode('latin-1')
        return [s, chk]


class W:
    def __init__(self):
        self.parts = []; self.n = 0
    def put(self, b):
        self.parts.append(b); self.n += len(b)
    def u8(self, v): self.put(bytes([v]))
    def i16(self, v): self.put(struct.pack('<h', v))
    def u16(self, v): self.put(struct.pack('<H', v))
    def i32(self, v): self.put(struct.pack('<i', v))
    def u32(self, v): self.put(struct.pack('<I', v))
    def f32(self, v): self.put(struct.pack('<f', v))
    def raw(self, b): self.put(b)
    def ustr(self, s):
        text, chk = s
        if chk & 0x8000:
            e = text.encode('utf-16-le'); self.i16(len(e) // 2); self.u16(chk); self.put(e)
        else:
            e = text.encode('latin-1'); self.i16(len(e)); self.u16(chk); self.put(e)
    def bytes(self):
        return b''.join(self.parts)


# ---------------------------------------------------------------- chunks
def r_chunks(r):
    out = []
    while True:
        cid = r.u8()
        if cid == 0:
            return out
        out.append([cid, r.raw(r.i32())])

def w_chunks(w, ch):
    for cid, data in ch:
        w.u8(cid); w.i32(len(data)); w.raw(data)
    w.u8(0)


# ---------------------------------------------------------------- object loaders
def r_values(r, strings):
    out = []
    for _ in range(r.i32()):
        name = r.ustr(); t = r.i32()
        if t == 2: v = r.ustr()
        elif t == 0: v = r.i32()
        elif t == 1: v = r.raw(4)
        else: raise ValueError(f'value type {t}')
        out.append([name, t, v])
    return out

def w_values(w, vals):
    w.i32(len(vals))
    for name, t, v in vals:
        w.ustr(name); w.i32(t)
        if t == 2: w.ustr(v)
        elif t == 0: w.i32(v)
        else: w.raw(v)

def r_base(r):
    o = {}
    o['flags'] = r.i32(); o['new_flags'] = r.i32(); o['bg'] = r.raw(4)
    o['qualifiers'] = [r.i16() for _ in range(8)]; o['qual_pad'] = r.raw(2)
    o['values'] = r_values(r, False)
    o['strings'] = r_values(r, True)
    mv = []
    for _ in range(r.u32()):
        name = r.ustr(); ext = r.ustr(); ident = r.u32(); data = r.raw(r.u32())
        mv.append([name, ext, ident, data])
    o['movements'] = mv
    bh = []
    for _ in range(r.i32()):
        bh.append([r.ustr(), r.raw(r.u32())])
    o['behaviours'] = bh
    fade_in = r.u8()
    if fade_in: raise ValueError('object fade-in transition not supported yet')
    fade_out = r.u8()
    if fade_out: raise ValueError('object fade-out transition not supported yet')
    return o

def w_base(w, o):
    w.i32(o['flags']); w.i32(o['new_flags']); w.raw(o['bg'])
    for q in o['qualifiers']: w.i16(q)
    w.raw(o['qual_pad'])
    w_values(w, o['values']); w_values(w, o['strings'])
    w.u32(len(o['movements']))
    for name, ext, ident, data in o['movements']:
        w.ustr(name); w.ustr(ext); w.u32(ident); w.u32(len(data)); w.raw(data)
    w.i32(len(o['behaviours']))
    for name, data in o['behaviours']:
        w.ustr(name); w.u32(len(data)); w.raw(data)
    w.u8(0); w.u8(0)

def r_active(r):
    o = r_base(r)
    has = r.u8(); o['has_anims'] = has
    anims = []
    if has:
        for _ in range(r.u32()):
            name = r.ustr(); dirs = []
            for _ in range(r.i32()):
                d = {'index': r.i32(), 'min': r.i32(), 'max': r.i32(), 'repeat': r.i32(), 'back_to': r.i32()}
                d['frames'] = [r.i32() for _ in range(r.i32())]
                dirs.append(d)
            anims.append({'name': name, 'dirs': dirs})
    o['anims'] = anims
    return o

def w_active(w, o):
    w_base(w, o); w.u8(o['has_anims'])
    if o['has_anims']:
        w.u32(len(o['anims']))
        for a in o['anims']:
            w.ustr(a['name']); w.i32(len(a['dirs']))
            for d in a['dirs']:
                for k in ('index', 'min', 'max', 'repeat', 'back_to'): w.i32(d[k])
                w.i32(len(d['frames']))
                for f in d['frames']: w.i32(f)

def r_text(r):
    o = r_base(r)
    o['head'] = r.raw(24)  # width, height, font, color, flags, unknown
    o['paragraphs'] = [[r.ustr(), r.u32()] for _ in range(r.u32())]
    return o

def w_text(w, o):
    w_base(w, o); w.raw(o['head']); w.u32(len(o['paragraphs']))
    for s, f in o['paragraphs']: w.ustr(s); w.u32(f)

def r_counter(r):
    o = r_base(r)
    o['head'] = r.raw(44)
    o['images'] = [r.u32() for _ in range(r.u32())]
    o['font'] = r.u32()
    return o

def w_counter(w, o):
    w_base(w, o); w.raw(o['head']); w.u32(len(o['images']))
    for i in o['images']: w.u32(i)
    w.u32(o['font'])

def r_ext(r):
    o = r_active(r)
    o['ext_type'] = r.i32()
    if o['ext_type'] == -1:
        o['ext_name'] = r.ustr(); o['ext_file'] = r.ustr(); o['ext_magic'] = r.u32(); o['ext_sub'] = r.ustr()
    o['data'] = r.raw(r.u32())
    return o

def w_ext(w, o):
    w_active(w, o); w.i32(o['ext_type'])
    if o['ext_type'] == -1:
        w.ustr(o['ext_name']); w.ustr(o['ext_file']); w.u32(o['ext_magic']); w.ustr(o['ext_sub'])
    w.u32(len(o['data'])); w.raw(o['data'])

def r_backdrop(r):   # type 1
    return {'obstacle': r.u32(), 'collision': r.u32(), 'image': r.i32()}

def w_backdrop(w, o):
    w.u32(o['obstacle']); w.u32(o['collision']); w.i32(o['image'])

def r_qbackdrop(r):  # type 0
    return {'obstacle': r.u32(), 'collision': r.u32(), 'body': r.raw(40)}

def w_qbackdrop(w, o):
    w.u32(o['obstacle']); w.u32(o['collision']); w.raw(o['body'])

def r_lives(r):  # 5 score / 6 lives
    o = r_base(r); o['player'] = r.u32(); o['images'] = [r.i32() for _ in range(r.i32())]
    o['tail'] = r.raw(20); return o

def w_lives(w, o):
    w_base(w, o); w.u32(o['player']); w.i32(len(o['images']))
    for i in o['images']: w.i32(i)
    w.raw(o['tail'])

LOADERS = {5: (r_lives, w_lives), 6: (r_lives, w_lives), 0: (r_qbackdrop, w_qbackdrop), 1: (r_backdrop, w_backdrop), 2: (r_active, w_active),
           3: (r_text, w_text), 7: (r_counter, w_counter)}
TYPE_NAMES = {0: 'Quick backdrop', 1: 'Backdrop', 2: 'Active', 3: 'String', 4: 'Question', 5: 'Score',
              6: 'Lives', 7: 'Counter', 8: 'RTF', 9: 'Sub-application'}

def loader_for(t):
    if t >= 32: return r_ext, w_ext
    if t in LOADERS: return LOADERS[t]
    raise ValueError(f'object type {t} not supported yet')


def r_object(r):
    o = {'type': r.i32(), 'handle': r.i32(), 'name': r.ustr(), 'transparent': r.i32(),
         'ink': r.i32(), 'ink_param': r.u32(), 'antialias': r.i32(), 'oflags': r.i32(),
         'icon_type': r.i32()}
    if o['icon_type'] != 1: raise ValueError('icon type')
    o['icon'] = r.i32()
    o['chunks'] = r_chunks(r)
    o['loader'] = loader_for(o['type'])[0](r)
    return o

def w_object(w, o):
    w.i32(o['type']); w.i32(o['handle']); w.ustr(o['name']); w.i32(o['transparent'])
    w.i32(o['ink']); w.u32(o['ink_param']); w.i32(o['antialias']); w.i32(o['oflags'])
    w.i32(o['icon_type']); w.i32(o['icon']); w_chunks(w, o['chunks'])
    loader_for(o['type'])[1](w, o['loader'])


# ---------------------------------------------------------------- events
def r_events(r):
    ev = {'version': r.u16(), 'frame_type': r.u16(), 'sections': []}
    while True:
        tag = r.raw(4).decode('ascii')
        if tag == 'Evts':
            n = r.u32(); data = r.raw(n)
            ev['sections'].append([tag, split_events(data)])
        elif tag == 'Rems':
            ev['sections'].append([tag, [[r.u32(), r.ustr()] for _ in range(r.u32())]])
        elif tag == 'EvOb':
            objs = []
            for _ in range(r.u32()):
                o = {'handle': r.u32(), 'otype': r.u16(), 'itype': r.u16(), 'name': r.ustr(),
                     'type_name': r.ustr(), 'flags': r.u16()}
                if o['otype'] == 1: o['item'] = r.u32(); o['inst'] = r.u32()
                elif o['otype'] == 2:
                    o['code'] = r.raw(4)
                    if o['code'] == b'OIC2': o['icon_buf'] = r.ustr()
                if o['otype'] == 3: o['sysq'] = r.u16()
                objs.append(o)
            ev['sections'].append([tag, objs])
        elif tag == 'EvCs':
            ev['sections'].append([tag, r.raw(20)])
        elif tag == 'EvEd':
            start = r.p
            cnt = r.i16(); real = r.i16() if cnt == -1 else cnt
            r.p += real * 6
            if cnt == -1:
                for _ in range(r.u16()): r.ustr()
            ev['sections'].append([tag, bytes(r.b[start:r.p])])
        elif tag in ('EvTs', 'EvLs'):
            start = r.p
            ver = r.u16()
            if tag == 'EvTs': r.p += 20 if ver != 1 else 16
            else: r.p += 16 if ver != 1 else 12
            ev['sections'].append([tag, bytes(r.b[start:r.p])])
        elif tag == 'E2Ts':
            ev['sections'].append([tag, r.raw(4 + struct.unpack_from('<I', r.b, r.p)[0])])
        elif tag == '!DNE':
            return ev
        else:
            raise ValueError(f'unknown event tag {tag!r} at {r.p}')

def split_events(data):
    out = []; p = 0
    while p < len(data):
        size = -struct.unpack_from('<h', data, p)[0]
        if size <= 0: raise ValueError(f'bad event size at {p}')
        out.append(data[p:p + size]); p += size
    return out

def w_events(w, ev):
    w.u16(ev['version']); w.u16(ev['frame_type'])
    for tag, body in ev['sections']:
        w.raw(tag.encode('ascii'))
        if tag == 'Evts':
            data = b''.join(body); w.u32(len(data)); w.raw(data)
        elif tag == 'Rems':
            w.u32(len(body))
            for h, v in body: w.u32(h); w.ustr(v)
        elif tag == 'EvOb':
            w.u32(len(body))
            for o in body:
                w.u32(o['handle']); w.u16(o['otype']); w.u16(o['itype']); w.ustr(o['name'])
                w.ustr(o['type_name']); w.u16(o['flags'])
                if o['otype'] == 1: w.u32(o['item']); w.u32(o['inst'])
                elif o['otype'] == 2:
                    w.raw(o['code'])
                    if o['code'] == b'OIC2': w.ustr(o['icon_buf'])
                if o['otype'] == 3: w.u16(o['sysq'])
        else:
            w.raw(body)
    w.raw(b'!DNE')


# ---------------------------------------------------------------- frame
def r_transition(r):
    return {'module': r.ustr(), 'name': r.ustr(), 'id': r.raw(4), 'tid': r.raw(4), 'duration': r.i32(),
            'flags': r.i32(), 'color': r.raw(4), 'params': r.raw(r.i32())}

def w_transition(w, t):
    w.ustr(t['module']); w.ustr(t['name']); w.raw(t['id']); w.raw(t['tid']); w.i32(t['duration'])
    w.i32(t['flags']); w.raw(t['color']); w.i32(len(t['params'])); w.raw(t['params'])

def r_frame(r):
    f = {'handle': r.i32(), 'name': r.ustr(), 'w': r.i32(), 'h': r.i32(), 'bg': r.raw(4), 'flags': r.u32(),
         'max_objects': r.i32(), 'garbage': r.i32()}
    f['password'] = r.raw(r.i32())
    f['view_x'] = r.i32(); f['view_y'] = r.i32()
    f['palette_size'] = r.i32(); f['palette'] = r.raw(1024)
    f['stamp'] = r.i32(); f['active_layer'] = r.i32()
    f['layers'] = [[r.ustr(), r.u32(), r.raw(8)] for _ in range(r.i32())]
    f['fade_in'] = r_transition(r) if r.u8() else None
    f['fade_out'] = r_transition(r) if r.u8() else None
    f['objects'] = []
    for _ in range(r.i32()):
        f['objects'].append(r_object(r))
    folders = []
    for _ in range(r.i32()):
        hdr = r.u32()
        if hdr == 0x70000004:
            folders.append([hdr, r.ustr(), [r.u32() for _ in range(r.u32())]])
        else:
            folders.append([hdr, None, [r.u32()]])
    f['folders'] = folders
    f['instances'] = [r.raw(32) for _ in range(r.i32())]
    f['events'] = r_events(r)
    f['chunks'] = r_chunks(r)
    return f

def w_frame(w, f):
    # body blocks first: their sizes go into the frame's "Ibs" size marker
    ob = W()
    ob.i32(len(f['objects']))
    for o in f['objects']: w_object(ob, o)
    ob.i32(len(f['folders']))
    for hdr, name, items in f['folders']:
        ob.u32(hdr)
        if hdr == 0x70000004:
            ob.ustr(name); ob.u32(len(items))
            for i in items: ob.u32(i)
        else:
            ob.u32(items[0])
    ob.i32(len(f['instances']))
    for i in f['instances']: ob.raw(i)
    ev = W(); w_events(ev, f['events'])
    pw = f['password']
    if len(pw) == 12 and pw[:4] == b'Ibs\x00':
        pw = pw[:4] + struct.pack('<II', ob.n, ev.n)

    w.i32(f['handle']); w.ustr(f['name']); w.i32(f['w']); w.i32(f['h']); w.raw(f['bg']); w.u32(f['flags'])
    w.i32(f['max_objects']); w.i32(f['garbage']); w.i32(len(pw)); w.raw(pw)
    w.i32(f['view_x']); w.i32(f['view_y']); w.i32(f['palette_size']); w.raw(f['palette'])
    w.i32(f['stamp']); w.i32(f['active_layer'])
    w.i32(len(f['layers']))
    for name, fl, coef in f['layers']: w.ustr(name); w.u32(fl); w.raw(coef)
    for t in (f['fade_in'], f['fade_out']):
        if t: w.u8(1); w_transition(w, t)
        else: w.u8(0)
    w.raw(ob.bytes())
    w.raw(ev.bytes())
    w_chunks(w, f['chunks'])


# ---------------------------------------------------------------- file
def find_frame_table(b):
    """Locate [N][N frame offsets][next offset] where offsets[0] == end of table."""
    import numpy as np
    L = len(b)
    for align in range(4):
        n = (L - align) // 4
        arr = np.frombuffer(b, dtype='<i4', count=n, offset=align).astype(np.int64)
        pos = np.arange(n, dtype=np.int64) * 4 + align
        cand = np.nonzero((arr[:-1] > 0) & (arr[:-1] < 1000) & (arr[1:] == pos[:-1] + 8 + 4 * arr[:-1]))[0]
        for c in cand[::-1]:
            t = int(pos[c]); cnt = int(arr[c])
            offs = list(struct.unpack_from('<%di' % cnt, b, t + 4))
            nxt = struct.unpack_from('<i', b, t + 4 + 4 * cnt)[0]
            if offs == sorted(offs) and offs[-1] < nxt <= L:
                return t, cnt, offs, nxt
    raise ValueError('frame table not found')


def r_head(b, t):
    """Split everything before the frame table; parse the image bank."""
    r = R(b, 0)
    if r.raw(4) != b'MFU2': raise ValueError('not an MFA file')
    r.p += 2 + 2 + 4 + 4 + 4; r.ustr(); r.ustr(); r.ustr(); r.raw(r.i32())
    if r.raw(4) != b'ATNF': raise ValueError('font bank')
    for _ in range(r.i32()):
        r.p += 12; r.raw(r.i32() or 92)
    if r.raw(4) != b'APMS': raise ValueError('sound bank')
    for _ in range(r.i32()):
        r.p += 12; dsz = r.i32(); r.p += 12; r.raw(dsz)
    if r.raw(4) != b'ASUM': raise ValueError('music bank')
    if r.i32() != 0: raise ValueError('music bank not empty: not supported yet')
    for bank in ('icons', 'images'):
        if r.raw(4) != b'AGMI': raise ValueError(bank)
        r.p += 4; pe = struct.unpack_from('<h', b, r.p + 2)[0]; r.p += 4 + 4 * pe
        if bank == 'images':
            pre = b[:r.p]
        cnt = r.i32(); imgs = []
        for _ in range(cnt):
            h, ck, ref, dsz = r.i32(), r.i32(), r.i32(), r.i32()
            imgs.append([h, ck, ref, r.raw(dsz + 20)])
    return {'pre_images': pre, 'images': imgs, 'post_images': b[r.p:t]}


def w_head(h):
    w = W(); w.raw(h['pre_images']); w.i32(len(h['images']))
    for hd, ck, ref, body in h['images']:
        w.i32(hd); w.i32(ck); w.i32(ref); w.i32(len(body) - 20); w.raw(body)
    w.raw(h['post_images'])
    return w.bytes()


def load(path):
    return load_bytes(open(path, 'rb').read())


def load_bytes(b):
    t, n, offs, nxt = find_frame_table(b)
    frames = []
    for i, off in enumerate(offs):
        r = R(b, off)
        frames.append(r_frame(r))
        end = offs[i + 1] if i + 1 < n else nxt
        if r.p != end:
            raise ValueError(f'frame {i} parsed to {r.p}, expected {end}')
    r = R(b, nxt)
    app_chunks = r_chunks(r)
    if r.p != len(b):
        raise ValueError(f'trailing data: parsed to {r.p} of {len(b)}')
    return {'head': r_head(b, t), 'frames': frames, 'app_chunks': app_chunks}


def save(m, path=None):
    head = w_head(m['head']); n = len(m['frames'])
    start = len(head) + 4 + 4 * n + 4
    blobs = []
    for f in m['frames']:
        w = W(); w_frame(w, f); blobs.append(w.bytes())
    offs = []; p = start
    for bl in blobs: offs.append(p); p += len(bl)
    out = W(); out.raw(head); out.i32(n)
    for o in offs: out.i32(o)
    out.i32(p)
    for bl in blobs: out.raw(bl)
    w_chunks(out, m['app_chunks'])
    data = out.bytes()
    if path: open(path, 'wb').write(data)
    return data


if __name__ == '__main__':
    src = sys.argv[1]
    orig = open(src, 'rb').read()
    m = load(src)
    print('frames:', len(m['frames']))
    tot_obj = tot_ev = 0
    for f in m['frames']:
        evs = sum(len(b) for tag, b in f['events']['sections'] if tag == 'Evts')
        tot_obj += len(f['objects']); tot_ev += evs
        kinds = {}
        for o in f['objects']:
            k = 'Extension' if o['type'] >= 32 else TYPE_NAMES.get(o['type'], o['type'])
            kinds[k] = kinds.get(k, 0) + 1
        print(f"  {f['name'][0]!r}: {f['w']}x{f['h']}, layers {len(f['layers'])}, objects {len(f['objects'])} {kinds}, "
              f"instances {len(f['instances'])}, top-level events {evs}")
    print('total objects', tot_obj, 'events', tot_ev)
    data = save(m)
    print('roundtrip identical:', data == orig, len(data), len(orig))


# ---------------------------------------------------------------- global values / strings (inside the app header)
def find_globals(m):
    """Locate the global values + global strings blocks in head['post_images'].
    Returns dict(start, end, values=[[name,type,val]...], strings=[...]) or None."""
    if '_globals' in m: return m['_globals']
    b = m['head']['post_images']
    res = None
    for p in range(0, min(len(b) - 8, 20000)):
        cnt = struct.unpack_from('<I', b, p)[0]
        if not 1 <= cnt <= 1000: continue
        try:
            r = R(b, p); vals = r_values(r, False)
            if not vals or any(v[1] not in (0, 1) for v in vals): continue
            if not all(v[0][1] & 0x8000 for v in vals): continue
            strs = r_values(r, True)
            if any(v[1] != 2 for v in strs): continue
            res = dict(start=p, end=r.p, values=vals, strings=strs)
            break
        except (ValueError, struct.error, UnicodeDecodeError):
            continue
    m['_globals'] = res
    return res


def set_globals(m, values, strings):
    g = find_globals(m)
    if g is None: raise ValueError('global values block not found')
    w = W(); w_values(w, values); w_values(w, strings)
    b = m['head']['post_images']
    m['head']['post_images'] = b[:g['start']] + w.bytes() + b[g['end']:]
    m.pop('_globals', None)
