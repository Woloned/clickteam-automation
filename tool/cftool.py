"""Clickteam Fusion 2.5 project (.mfa) <-> folder of text files.

  python cftool.py export  Game.mfa  Game_src            all frames -> text (events, objects, index)
  python cftool.py build   Game.mfa  Game_src  Out.mfa   apply edited events.txt files, verify, write Out.mfa
  python cftool.py check   Game.mfa                      every event -> text -> event must give the same bytes
  python cftool.py run     Game.mfa  script.py Out.mfa   run a Python edit script with `p` = Project (see cfproject.py)
"""
import sys, os, re, struct, collections, time, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import mfa, cfevents as C, cfframe as F, cfproject as P

VERSION = '0.1.0'
APP_NAME = 'Clickteam Automation'
RELEASE_NAME = 'clickteam-automation'
BUILDS = os.path.join(os.path.dirname(HERE), 'builds')


def default_output(path, export_text=False, overwrite=False):
    stem = os.path.splitext(os.path.basename(path))[0]
    output = os.path.join(BUILDS, stem + ('_src' if export_text else '-edited.mfa'))
    if not export_text and not overwrite:
        number = 2
        while os.path.lexists(output):
            output = os.path.join(BUILDS, '%s-edited-%d.mfa' % (stem, number))
            number += 1
    return output


def validate_output(source, output, force=False):
    if not force and (os.path.lexists(output)
            or os.path.normcase(os.path.realpath(source)) == os.path.normcase(os.path.realpath(output))):
        raise FileExistsError('output already exists: %s (use --overwrite to replace it)' % output)

HEADER = """#! events of frame "{name}" — exported by Clickteam Automation. Edit, then run: cftool.py build
#! * condition / + more conditions / - Object : action. Parameters in {{}}. Indent 2 spaces = child events / group content.
#! Blank line separates events. // comment. ;; at line end = hidden settings (off = disabled event).
"""


def safe(name):
    return re.sub(r'[\\/:*?"<>|]', '_', name).strip()


def frame_dir(out, i, name):
    return os.path.join(out, 'frames', '%02d %s' % (i + 1, safe(name)))


def describe_objects(fe):
    fr = fe.ft.fr
    lines = []
    inst = collections.defaultdict(list)
    for b in fe.f['instances']:
        x, y, _, ih, fl, layer, _, item, par = struct.unpack('<iiIihhIIi', b)
        inst[item].append((x, y, layer))
    evob_by_item = {e.get('item'): e for e in fe.sections()['EvOb'] if e['otype'] == 1}
    for o in fe.f['objects']:
        t = o['type']
        tn = TYPE = P.TYPE_NAMES.get(t) or ('Extension: ' + o['loader'].get('ext_name', ['?'])[0] if isinstance(o.get('loader'), dict) and t >= 32 else str(t))
        e = evob_by_item.get(o['handle'])
        lines.append('%s   [%s]%s' % (o['name'][0], tn, '' if e else '   (not used in events)'))
        L = o.get('loader') if isinstance(o.get('loader'), dict) else {}
        if L.get('values'):
            lines.append('  values: ' + ', '.join('%d %s=%s' % (i, v[0][0] or '?', fmt_val(v)) for i, v in enumerate(L['values'])))
        if L.get('strings'):
            lines.append('  strings: ' + ', '.join('%d %s=%s' % (i, v[0][0] or '?', C.q(v[2][0]) if v[1] == 2 else fmt_val(v)) for i, v in enumerate(L['strings'])))
        fl = flag_names(o)
        if fl: lines.append('  flags: ' + ', '.join('%d %s' % (i, n) for i, n in enumerate(fl) if n))
        if L.get('anims'):
            parts = []
            for i, a in enumerate(L['anims']):
                if not a['dirs']: continue
                nm = a['name'][0]
                nfr = max(len(d['frames']) for d in a['dirs'])
                dirs = ','.join(str(d['index']) for d in a['dirs'])
                parts.append('%d%s(dirs %s, %d fr)' % (i, ' "%s"' % nm if nm else '', dirs, nfr))
            if parts: lines.append('  animations: ' + '; '.join(parts))
        if L.get('movements'):
            lines.append('  movements: ' + ', '.join((m[0][0] or '?') + (' [%s]' % m[1][0] if m[1][0] else '') for m in L['movements']))
        if L.get('behaviours'):
            lines.append('  behaviours: ' + ', '.join(b[0][0] for b in L['behaviours']))
        if inst.get(o['handle']):
            pts = inst[o['handle']]
            lines.append('  in frame: ' + '; '.join('%d,%d layer %d' % p for p in pts[:8]) + (' ... (%d total)' % len(pts) if len(pts) > 8 else ''))
    q = [e for e in fe.sections()['EvOb'] if e['otype'] == 3]
    if q:
        lines.append('')
        for e in q: lines.append('%s   [qualifier]' % e['name'][0])
    return '\n'.join(lines) + '\n'


def fmt_val(v):
    if v[1] == 0: return str(v[2])
    if v[1] == 1: return repr(struct.unpack('<f', v[2])[0])
    return C.q(v[2][0])


def flag_names(o):
    for cid, d in o.get('chunks', []):
        if cid == 57:
            try:
                r = mfa.R(d); n = r.i32(); out = []
                for _ in range(n): out.append(r.ustr()[0]); r.p += 8
                return out
            except Exception: return []
    return []


def build_index(fe, text):
    """loops, timer events, groups, global values and per-object use with line numbers of events.txt"""
    lines = text.splitlines()
    idx = collections.defaultdict(lambda: collections.defaultdict(list))
    event_line = 0; group = []
    for no, ln in enumerate(lines, 1):
        s = ln.strip()
        if not s or s.startswith('#!'): continue
        for m in re.finditer(r'Start loop \{("[^"]*")\}', s): idx['loops'][m.group(1)].append('start %d' % no)
        for m in re.finditer(r'On loop \{("[^"]*")\}', s): idx['loops'][m.group(1)].append('on %d' % no)
        for m in re.finditer(r'loop name \{("[^"]*")\}', s): idx['loops'][m.group(1)].append(('on ' if s.startswith('*') or s.startswith('+') else 'start ') + str(no))
        for m in re.finditer(r'Fire event \{("[^"]*")\}', s): idx['timer events'][m.group(1)].append('fire %d' % no)
        for m in re.finditer(r'On timer event \{("[^"]*")\}', s): idx['timer events'][m.group(1)].append('on %d' % no)
        for m in re.finditer(r'group \{group ("[^"]*"|\d+)\}', s): idx['groups'][m.group(1)].append('%s %d' % ('activate' if 'Activate' in s else 'deactivate', no))
        for m in re.finditer(r'Group \{("(?:[^"]|"")*")', s): idx['groups'][m.group(1)].append('defined %d' % no)
        for m in re.finditer(r'(Global(?:Str)?(?:\.[A-Za-z_]\w*|\[\d+\]))', s):
            setline = s.startswith('-') and re.match(r'-\s*' + re.escape(m.group(1)) + r'\s*(=|\+=|-=)', s)
            idx['globals'][m.group(1)].append(('set ' if setline else '') + str(no))
        mm = re.match(r'-\s*(\[[^\]]+\]|[A-Za-z_]\w*)\.(\$?\w+)\s*(=|\+=|-=)', s)
        if mm: idx['variables set'][mm.group(1) + '.' + mm.group(2)].append(str(no))
    out = []
    for sect in ('groups', 'loops', 'timer events', 'globals', 'variables set'):
        if not idx[sect]: continue
        out.append('== %s (line numbers in events.txt)' % sect)
        for k in sorted(idx[sect]):
            v = idx[sect][k]
            out.append('%s: %s' % (k, ', '.join(v[:40]) + (' ... %d more' % (len(v) - 40) if len(v) > 40 else '')))
        out.append('')
    return '\n'.join(out)


def export(path, out):
    t0 = time.time()
    p = P.Project.load(path)
    os.makedirs(out, exist_ok=True)
    summary = []
    for i, name in enumerate(p.frame_names):
        fe = p.frame(name)
        d = frame_dir(out, i, name); os.makedirs(d, exist_ok=True)
        text = fe.events_text()
        full = HEADER.format(name=name) + '\n' + text
        open(os.path.join(d, 'events.txt'), 'w', encoding='utf-8', newline='\n').write(full)
        open(os.path.join(d, 'objects.txt'), 'w', encoding='utf-8', newline='\n').write(describe_objects(fe))
        open(os.path.join(d, 'index.txt'), 'w', encoding='utf-8', newline='\n').write(build_index(fe, full))
        summary.append('%02d %s: %d events, %d objects, %dx%d' % (i + 1, name, len(fe.events_bytes()), len(fe.f['objects']), fe.f['w'], fe.f['h']))
    gv, gs = p.globals()
    app = ['source: %s' % os.path.abspath(path), 'exported: %s' % time.strftime('%Y-%m-%d %H:%M'), '', 'frames:'] + summary + \
          ['', 'global values: ' + ', '.join('%d %s' % x for x in enumerate(gv)), 'global strings: ' + ', '.join('%d %s' % x for x in enumerate(gs))]
    open(os.path.join(out, 'app.txt'), 'w', encoding='utf-8', newline='\n').write('\n'.join(app) + '\n')
    st = os.stat(path)
    json.dump({'source': os.path.abspath(path), 'size': st.st_size, 'mtime': int(st.st_mtime), 'frames': p.frame_names,
               'hashes': {n: C_hash(p.frame(n).events_text()) for n in p.frame_names}},
              open(os.path.join(out, '.cftool.json'), 'w'), indent=1)
    print('exported %d frames to %s in %.1fs' % (len(p.frame_names), out, time.time() - t0))


def C_hash(t):
    import hashlib
    return hashlib.sha1(P.norm_text(t).encode('utf-8')).hexdigest()


def strip_header(t):
    return '\n'.join(l for l in t.splitlines() if not l.startswith('#!')) + '\n'


def build(path, src, out):
    t0 = time.time()
    p = P.Project.load(path)
    meta_path = os.path.join(src, '.cftool.json')
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    st = os.stat(path)
    same_source = meta.get('size') == st.st_size and meta.get('mtime') == int(st.st_mtime)
    if meta and not same_source:
        print('note: %s changed since export; comparing every frame' % path)
    changed = []
    for i, name in enumerate(p.frame_names):
        fn = os.path.join(frame_dir(src, i, name), 'events.txt')
        if not os.path.exists(fn): continue
        text = strip_header(open(fn, encoding='utf-8').read())
        if same_source and meta.get('hashes', {}).get(name) == C_hash(text): continue
        fe = p.frame(name)
        if P.norm_text(text) == P.norm_text(fe.events_text()): continue
        try:
            n = fe.set_events_text(text)
        except C.CFError as e:
            sys.exit('ERROR in %s: %s' % (fn, e))
        changed.append('%s (%d events)' % (name, n))
    if not changed: print('nothing changed'); return
    size = p.save(out)
    print('built %s (%d bytes) in %.1fs; changed: %s' % (out, size, time.time() - t0, '; '.join(changed)))


def check(path):
    p = P.Project.load(path); bad = 0; n = 0
    for name in p.frame_names:
        fe = p.frame(name)
        ft2 = F.FrameText(p.app, fe.f, p.cat); txt = ft2.export_text(); ft2.export = lambda: []
        evs, rems = ft2.import_text(txt)
        orig = fe.events_bytes()
        same = sum(1 for a, b in zip(evs, orig) if a == b or C.norm_event(a) == C.norm_event(b))
        differ = max(len(orig), len(evs)) - same
        n += len(orig); bad += differ
        print('%-14s %6d events, %d differ' % (name, len(orig), differ))
    print('total %d events, %d differ (comment handles and Fusion junk bytes ignored)' % (n, bad))
    return bad


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--version', action='version', version=APP_NAME + ' ' + VERSION)
    commands = parser.add_subparsers(dest='command', required=True)
    for name, help_text in [('export', 'Export frames to text'),
                            ('build', 'Build edited text into a new MFA'),
                            ('run', 'Execute a trusted Python edit script'),
                            ('check', 'Check event text round-trip')]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument('source', help='Source MFA file')
        if name == 'build': command.add_argument('src', help='Exported text folder')
        if name == 'run': command.add_argument('script', help='Trusted Python script (executes code)')
        if name != 'check':
            command.add_argument('output', nargs='?', help='Output path (default: builds/ next to tool/)')
        if name in ('build', 'run'):
            command.add_argument('--overwrite', '--force', dest='overwrite', action='store_true',
                                 help='Allow replacing the output, including the source MFA (pass its path as output)')
    args = parser.parse_args(argv)
    try:
        if args.command == 'check': return 1 if check(args.source) else 0
        overwrite = getattr(args, 'overwrite', False)
        out = args.output or default_output(args.source, args.command == 'export', overwrite)
        if args.command == 'export':
            export(args.source, out)
        else:
            validate_output(args.source, out, overwrite)
            if args.command == 'build':
                build(args.source, args.src, out)
            else:
                p = P.Project.load(args.source)
                with open(args.script, encoding='utf-8-sig') as fh: code = fh.read()
                exec(compile(code, args.script, 'exec'), {'p': p, 'P': P, 'C': C, '__name__': '__cftool__'})
                print('saved', p.save(out), 'bytes to', out)
    except (OSError, ValueError, C.CFError) as exc:
        parser.exit(1, 'ERROR: %s\n' % exc)
    return 0


if __name__ == '__main__':
    sys.exit(main())
