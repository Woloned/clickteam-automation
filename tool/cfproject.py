"""Read and edit Clickteam Fusion 2.5 project files (.mfa).

    p = Project.load('Game.mfa')
    fr = p.frame('Main')
    text = fr.events_text()                 # whole frame as readable text
    fr.set_events_text(text2)                # compile text back (unchanged events keep their bytes)
    fr.clone_object('Sprite', 'SpriteCopy') # copy sprites and initial values
    p.save('out.mfa')                        # writes + verifies by reloading
"""
import copy, os, struct, re, zlib, hashlib, collections
import mfa
import cfevents as C
import cfframe as F

TYPE_NAMES = {0: 'Quick backdrop', 1: 'Backdrop', 2: 'Active', 3: 'String', 4: 'Question', 5: 'Score', 6: 'Lives',
              7: 'Counter', 8: 'RTF', 9: 'Sub-application'}
EVOB_TYPENAME = {2: 'Sprite', 3: 'Text', 7: 'Counter'}


class Project:
    def __init__(self, app, path=None):
        self.app = app; self.path = path
        self.cat = C.Catalog()
        self._frames = {}

    @classmethod
    def load(cls, path):
        return cls(mfa.load(path), path)

    @property
    def frame_names(self):
        return [f['name'][0] for f in self.app['frames']]

    def frame(self, name):
        if name not in self._frames:
            f = next((f for f in self.app['frames'] if f['name'][0] == name), None)
            if f is None: raise KeyError('no frame %r (have: %s)' % (name, ', '.join(self.frame_names)))
            self._frames[name] = FrameEdit(self, f)
        return self._frames[name]

    # ---------------------------------------------------------- globals
    def globals(self):
        g = mfa.find_globals(self.app)
        return [v[0][0] for v in g['values']], [v[0][0] for v in g['strings']]

    def add_global_value(self, name, value=0):
        g = mfa.find_globals(self.app)
        names = [v[0][0] for v in g['values']]
        if name in names: return names.index(name)
        g['values'].append([[name, 0x8000], 0, int(value)])
        mfa.set_globals(self.app, g['values'], g['strings'])
        self._reset_frames()
        return len(names)

    def add_global_string(self, name, value=''):
        g = mfa.find_globals(self.app)
        names = [v[0][0] for v in g['strings']]
        if name in names: return names.index(name)
        g['strings'].append([[name, 0x8000], 2, [value, 0x8000]])
        mfa.set_globals(self.app, g['values'], g['strings'])
        self._reset_frames()
        return len(names)

    def _reset_frames(self):
        for fe in self._frames.values(): fe.refresh()

    # ---------------------------------------------------------- images
    def add_image(self, w, h, rgba, hotspot=(0, 0), action=(0, 0)):
        """rgba: list/bytes of w*h (r,g,b,a). Returns the new image handle."""
        imgs = self.app['head']['images']
        handle = max(i[0] for i in imgs) + 1 if imgs else 1
        body = encode_image(w, h, rgba, hotspot, action)
        imgs.append([handle, sum(body) & 0xffff, 1, body])
        return handle

    def replace_image(self, handle, w, h, rgba, hotspot=(0, 0), action=(0, 0)):
        """Replace the picture of an existing image bank entry (all frames that use this handle change)."""
        imgs = self.app['head']['images']
        for i, e in enumerate(imgs):
            if e[0] == handle:
                body = encode_image(w, h, rgba, hotspot, action); e = list(e); e[1] = sum(body) & 0xffff; e[3] = body
                imgs[i] = e if isinstance(imgs[i], list) else tuple(e)
                return
        raise KeyError(handle)

    def image(self, handle):
        for h, ck, ref, body in self.app['head']['images']:
            if h == handle: return decode_image(body)
        raise KeyError(handle)

    # ---------------------------------------------------------- save
    def save(self, path, verify=True):
        path = os.fspath(path)
        for fe in self._frames.values(): fe.flush()
        data = mfa.save(self.app)
        if verify:
            m2 = mfa.load_bytes(data)
            if mfa.save(m2) != data: raise RuntimeError('verification failed: file does not re-save identically')
            for name, fe in self._frames.items():
                f2 = next(f for f in m2['frames'] if f['name'][0] == name)
                if dict(f2['events']['sections'])['Evts'] != fe.events_bytes():
                    raise RuntimeError('verification failed: events of %s differ after reload' % name)
                if fe._text_set is not None:
                    ft = F.FrameText(m2, f2, self.cat)
                    again = ft.export_text()
                    if norm_text(again) != norm_text(fe._text_set):
                        a = norm_text(again).splitlines(); b = norm_text(fe._text_set).splitlines()
                        diff = [x for x in __import__('difflib').unified_diff(b, a, lineterm='', n=1)][:20]
                        raise RuntimeError('verification failed: %s exports differently than written:\n%s' % (name, '\n'.join(diff)))
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'wb') as fh: fh.write(data)
        os.replace(tmp, path)
        return len(data)


def norm_text(t):
    return '\n'.join(l.rstrip() for l in t.strip().splitlines() if l.strip()) + '\n'


class FrameEdit:
    def __init__(self, proj, frame):
        self.p = proj; self.f = frame
        self._text_set = None
        self.refresh()

    def refresh(self):
        self.ft = F.FrameText(self.p.app, self.f, self.p.cat)

    @property
    def name(self): return self.f['name'][0]

    def sections(self): return dict(self.f['events']['sections'])

    def events_bytes(self): return self.sections()['Evts']

    def set_section(self, tag, value):
        for s in self.f['events']['sections']:
            if s[0] == tag: s[1] = value; return
        raise KeyError(tag)

    # ---------------------------------------------------------- events
    def events_text(self):
        return self.ft.export_text()

    def set_events_text(self, text):
        evs, rems = self.ft.import_text(text)
        self.set_section('Evts', evs)
        self.set_section('Rems', rems)
        self.refresh()
        self._text_set = self.ft.export_text()     # canonical form, checked again after saving
        return len(evs)

    def flush(self):
        pass

    # ---------------------------------------------------------- objects
    def evob(self, name):
        for e in self.sections()['EvOb']:
            if e['name'][0] == name: return e
        return None

    def object(self, name):
        for o in self.f['objects']:
            if o['name'][0] == name: return o
        return None

    def objects(self):
        return self.f['objects']

    def clone_object(self, src, new, place=None, values=None, strings=None):
        """Copy object `src` of this frame as `new` (same sprites, movements, values). Returns the new object.
        place=(x, y, layer) also puts one instance in the frame. values/strings: {name: initial value} to change."""
        if self.object(new) or self.evob(new): raise ValueError('object %s already exists in %s' % (new, self.name))
        o = self.object(src)
        if o is None: raise KeyError('no object %s in %s' % (src, self.name))
        n = copy.deepcopy(o)
        n['handle'] = free_number({x['handle'] for x in self.f['objects']})
        n['name'] = [new, 0x8000]
        self.f['objects'].append(n)
        self.f['folders'].append([0x70000005, None, [n['handle']]])
        se = self.evob(src)
        evobs = self.sections()['EvOb']
        eh = free_number({e['handle'] for e in evobs})
        if se is not None:
            e = copy.deepcopy(se); e['handle'] = eh; e['name'] = [new, 0x8000]; e['item'] = n['handle']; e['inst'] = 0xffffffff
        else:
            e = {'handle': eh, 'otype': 1, 'itype': o['type'], 'name': [new, 0x8000],
                 'type_name': [EVOB_TYPENAME.get(o['type'], ''), 0x8000], 'flags': 0, 'item': n['handle'], 'inst': 0xffffffff}
        evobs.append(e)
        if values: self.set_values(new, values)
        if strings: self.set_values(new, strings, strings=True)
        if place: self.add_instance(new, *place)
        self.refresh()
        return n

    def delete_object(self, name):
        """Remove object `name` from this frame: object, folder entry, event-editor entry (EvOb), instances.
        Events must not use it any more (set_events_text first / check the text)."""
        o = self.object(name)
        if o is None: raise KeyError(name)
        h = o['handle']
        self.f['objects'] = [x for x in self.f['objects'] if x is not o]
        folders = []
        for fd in self.f['folders']:
            items = [i for i in fd[2] if i != h]
            if items or not fd[2]: folders.append([fd[0], fd[1], items])
        self.f['folders'] = folders
        self.f['instances'] = [i for i in self.f['instances'] if struct.unpack_from('<I', i, 24)[0] != h]
        evobs = self.sections()['EvOb']
        evobs[:] = [e for e in evobs if not (e['name'][0] == name and e.get('item') == h)]
        self.refresh()

    def add_object_ref(self, name):
        """Make an existing frame object usable in events (adds it to the event editor list)."""
        if self.evob(name): return self.evob(name)
        o = self.object(name)
        if o is None: raise KeyError(name)
        evobs = self.sections()['EvOb']
        e = {'handle': free_number({x['handle'] for x in evobs}), 'otype': 1, 'itype': o['type'], 'name': [name, 0x8000],
             'type_name': [EVOB_TYPENAME.get(o['type'], ''), 0x8000], 'flags': 0, 'item': o['handle'], 'inst': 0xffffffff}
        evobs.append(e); self.refresh(); return e

    def rename_object(self, old, new):
        o = self.object(old); e = self.evob(old)
        if o is None and e is None: raise KeyError(old)
        if o is not None: o['name'] = [new, 0x8000]
        if e is not None: e['name'] = [new, 0x8000]
        self.refresh()

    def add_instance(self, name, x, y, layer=0):
        o = self.object(name)
        used = {struct.unpack_from('<i', i, 12)[0] for i in self.f['instances']}
        ih = free_number(used)
        self.f['instances'].append(struct.pack('<iiIihhIIi', x, y, 0, ih, 1, layer, 0, o['handle'], -1))

    def set_values(self, name, mapping, strings=False):
        """Set initial alterable values (or strings) by name; new names are appended as new variables."""
        o = self.object(name)
        L = o['loader']; key = 'strings' if strings else 'values'
        vals = L[key]
        names = [v[0][0] for v in vals]
        for k, v in mapping.items():
            if k in names:
                i = names.index(k)
            else:
                vals.append([[k, 0x8000], 2 if strings else 0, ['', 0x8000] if strings else 0]); names.append(k); i = len(vals) - 1
            if strings: vals[i][1] = 2; vals[i][2] = [str(v), 0x8000]
            elif isinstance(v, float):
                # Fusion 2.5 rejects frames with floating-point initial values of this type.
                raise ValueError('float initial value for %s.%s is not supported (Fusion fails to load the frame); use int' % (name, k))
            else:
                vals[i][1] = 0; vals[i][2] = int(v)
        self.refresh()

    def set_animation(self, name, anim, direction_frames, speed=50, repeat=0, back_to=0):
        """direction_frames: {direction (0-31): [image handles]}"""
        o = self.object(name); L = o['loader']
        L['has_anims'] = 1
        while len(L['anims']) <= anim: L['anims'].append({'name': ['', 0x8000], 'dirs': []})
        a = L['anims'][anim]
        a['dirs'] = [{'index': d, 'min': speed, 'max': speed, 'repeat': repeat, 'back_to': back_to, 'frames': list(fr)}
                     for d, fr in sorted(direction_frames.items())]


def free_number(used, start=0):
    i = start
    while i in used: i += 1
    return i


# ---------------------------------------------------------- image codec (image bank entries)
def encode_image(w, h, rgba, hot=(0, 0), act=(0, 0)):
    row = (w + w % 2) * 3          # Pad colour rows to an even number of pixels.
    arow = w + (-w) % 4
    color = bytearray(row * h); alpha = bytearray(arow * h)
    for y in range(h):
        for x in range(w):
            r, g, b, a = rgba[y * w + x]
            p = y * row + x * 3
            color[p:p + 3] = bytes((b, g, r))
            alpha[y * arow + x] = a
    raw = bytes(color) + bytes(alpha)
    return struct.pack('<hhBBhhhhh4sI', w, h, 4, 0x18, 0, hot[0], hot[1], act[0], act[1], b'\0\0\0\0', len(raw)) + zlib.compress(raw, 9)


def decode_image(body):
    w, h, gfx, flags, _, hx, hy, ax, ay, tr, size = struct.unpack_from('<hhBBhhhhh4sI', body, 0)
    raw = zlib.decompress(body[24:]) if flags & 0x10 or True else body[24:]
    row = (w + w % 2) * 3; arow = w + (-w) % 4
    px = []
    for y in range(h):
        for x in range(w):
            b, g, r = raw[y * row + x * 3:y * row + x * 3 + 3]
            a = raw[row * h + y * arow + x] if len(raw) >= row * h + arow * h else 255
            px.append((r, g, b, a))
    return dict(w=w, h=h, hot=(hx, hy), action=(ax, ay), rgba=px)
