"""Navigate the event sheets exported by cftool.

  python cfmap.py latest [DIR]                     Export the most recently modified MFA in DIR.
  python cfmap.py tree FRAME [FILTER] [-d N]        Show the group tree up to depth N.
  python cfmap.py show FRAME GROUP [-o] [-c] [-m N]  Show a group. -o hides actions, -c collapses subgroups, and -m limits lines.
  python cfmap.py links FRAME GROUP                 Show group references, timers, loops and writes.
  python cfmap.py find FRAME REGEX [-s] [-m N]       Find matches by group. -s shows counts only.
  python cfmap.py event FRAME LINE [-p]             Show the event and its children. -p selects the top-level parent event.
  python cfmap.py where FRAME LINE                  Show the group path for a line.
  python cfmap.py loop FRAME NAME                   Find where a loop or timer starts and where it is handled.

FRAME is part of a frame name. GROUP is part of a group name or an ID such as "id 1320".
Use --src DIR or CFSRC to select an export directory. The default is builds/Game_src in the tool's parent directory.
"""
import os, re, sys, glob, subprocess, collections

SRC = os.environ.get('CFSRC', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'builds', 'Game_src'))
GRP = re.compile(r'^(\s*)\* Group \{"(.*)" id (\d+)([^}]*)\}')
LOOP_START = re.compile(r'Start loop (?:for each one of [^,]+, loop name )?\{(.+?)\}(?: \{|$)')
LOOP_ON = re.compile(r'(?:On loop|On each one of [^,]+, loop name) \{(.+?)\}')
T_FIRE = re.compile(r'Fire event \{(.+?)\} after')
T_ON = re.compile(r'On timer event \{(.+?)\}')
G_ACT = re.compile(r'(Activate|Deactivate) group \{group "(.+?)"\}')
WRITE = re.compile(r'^\s*- ([A-Za-z_\[\]. 0-9]+?)\.(\$?[A-Za-z_0-9]+) (=|\+=|-=) ')
ACT_OBJ = re.compile(r'^\s*- ([^:.{]+?) : ')


def ind(l): return len(l) - len(l.lstrip(' '))


class Frame:
    def __init__(self, name):
        ds = sorted(glob.glob(os.path.join(SRC, 'frames', '*')))
        hit = [d for d in ds if name.lower() in os.path.basename(d).lower()]
        if not hit: sys.exit('No frame matching %r in %s' % (name, SRC))
        self.dir = hit[0]
        self.L = open(os.path.join(self.dir, 'events.txt'), encoding='utf-8').read().split('\n')
        self.groups = []   # (start, end, indent, name, id, flags, parent_index)
        stack = []
        for i, l in enumerate(self.L):
            m = GRP.match(l)
            if m:
                g = dict(s=i, e=None, ind=len(m.group(1)), name=m.group(2), id=m.group(3), fl=m.group(4).strip(),
                         parent=stack[-1] if stack else None, n=len(self.groups))
                self.groups.append(g); stack.append(g['n'])
            elif l.strip().startswith('* End group') and stack:
                self.groups[stack.pop()]['e'] = i
        for g in self.groups:
            if g['e'] is None: g['e'] = len(self.L) - 1

    def path(self, line):
        p = [g for g in self.groups if g['s'] <= line <= g['e']]
        return p

    def group_of(self, line):
        p = self.path(line)
        return p[-1] if p else None

    def gname(self, g):
        return g['name'] if g else '(outside groups)'

    def find_group(self, q):
        if q.startswith('id '):
            r = [g for g in self.groups if g['id'] == q[3:].strip()]
        else:
            r = [g for g in self.groups if g['name'] == q] or [g for g in self.groups if q.lower() in g['name'].lower()]
        if not r: sys.exit('No group matching %r' % q)
        if len(r) > 1:
            print('Multiple matching groups:'); [print('  %s  (id %s, lines %d-%d)' % (g['name'], g['id'], g['s'] + 1, g['e'] + 1)) for g in r]
            sys.exit(0)
        return r[0]

    def event_bounds(self, line):
        i = line
        while i > 0 and not self.L[i].lstrip().startswith('*'): i -= 1
        k = ind(self.L[i]); j = i + 1
        while j < len(self.L):
            l = self.L[j]
            if l.strip() and ind(l) <= k and (l.lstrip().startswith('*') or l.lstrip().startswith('//')): break
            j += 1
        while j > i + 1 and not self.L[j - 1].strip(): j -= 1
        return i, j - 1

    def comment_after(self, g):
        for l in self.L[g['s'] + 1:min(g['e'], g['s'] + 6)]:
            s = l.strip()
            if s.startswith('//'):
                s = re.sub(r'\s*;;.*$', '', s[2:]).strip()
                if s: return s
            elif s: break
        return ''

    def n_events(self, g, own=True):
        c = 0; inner = [x for x in self.groups if x['parent'] == g['n']] if own else []
        for i in range(g['s'] + 1, g['e']):
            if any(x['s'] <= i <= x['e'] for x in inner): continue
            s = self.L[i].lstrip()
            if s.startswith('* ') and not s.startswith('* End ') and not s.startswith('* Group'): c += 1
        return c


def names(expr):
    return expr.strip()


def cmd_tree(f, flt=None, depth=99):
    for g in f.groups:
        d = 0; p = g['parent']
        while p is not None: d += 1; p = f.groups[p]['parent']
        if d > depth: continue
        if flt and flt.lower() not in g['name'].lower(): continue
        fl = ' [inactive]' if 'inactive' in g['fl'] else ''
        off = ' [off]' if ';; off' in f.L[g['s']] else ''
        c = f.comment_after(g)
        print('%s%s  {%d-%d, %d events%s%s}%s' % ('  ' * d, g['name'], g['s'] + 1, g['e'] + 1, f.n_events(g), fl, off,
                                                ('  // ' + c[:90]) if c else ''))


def cmd_show(f, q, outline=False, collapse=False, maxn=0):
    g = f.find_group(q)
    inner = [x for x in f.groups if x['parent'] == g['n']]
    out = []; i = g['s']
    while i <= g['e']:
        l = f.L[i]
        sub = next((x for x in inner if x['s'] == i), None)
        if collapse and sub:
            out.append('%d: %s' % (i + 1, l)); out.append('%s  ... %d events, lines %d-%d (cfmap show "%s")' % (
                ' ' * sub['ind'], f.n_events(sub, own=False), sub['s'] + 1, sub['e'] + 1, sub['name']))
            i = sub['e'] + 1; continue
        if outline and l.lstrip().startswith('- '): i += 1; continue
        if outline and not l.strip() and out and not out[-1].split(': ', 1)[-1].strip(): i += 1; continue
        out.append('%d: %s' % (i + 1, l)); i += 1
    if maxn and len(out) > maxn:
        out = out[:maxn] + ['... %d more lines (increase -m or omit it)' % (len(out) - maxn)]
    print('\n'.join(out))


def scan(f, a, b):
    r = collections.defaultdict(list)
    for i in range(a, b + 1):
        l = f.L[i]
        for m in LOOP_START.finditer(l): r['loop_start'].append((m.group(1), i))
        for m in LOOP_ON.finditer(l): r['loop_on'].append((m.group(1), i))
        for m in T_FIRE.finditer(l): r['t_fire'].append((m.group(1), i))
        for m in T_ON.finditer(l): r['t_on'].append((m.group(1), i))
        for m in G_ACT.finditer(l): r[m.group(1).lower()].append((m.group(2), i))
        m = WRITE.match(l)
        if m: r['write'].append((m.group(1).strip() + '.' + m.group(2), i))
    return r


def lit(expr):
    """("Attack_" + Str$(..)) -> ('Attack_', True); "Win" -> ('Win', False)"""
    m = re.match(r'^"([^"]*)"$', expr)
    if m: return m.group(1), False
    m = re.match(r'^"([^"]*)"\s*\+', expr)
    if m: return m.group(1), True
    return expr, True


def match_names(a, b):
    (x, dx), (y, dy) = lit(a), lit(b)
    if not dx and not dy: return x == y
    if dx and not dy: return y.startswith(x) and x != ''
    if dy and not dx: return x.startswith(y) and y != ''
    return x == y


ALL = {}


def all_scan(f):
    if 'x' not in ALL: ALL['x'] = scan(f, 0, len(f.L) - 1)
    return ALL['x']


def where_list(f, items, name):
    gs = collections.OrderedDict()
    for n, i in items:
        if match_names(n, name): gs.setdefault(f.gname(f.group_of(i)), []).append(i + 1)
    return '; '.join('%s (%s)' % (g, ', '.join(map(str, v[:4])) + ('…' if len(v) > 4 else '')) for g, v in gs.items()) or '-'


def cmd_links(f, q):
    g = f.find_group(q)
    r = scan(f, g['s'], g['e']); A = all_scan(f)
    print('%s  id %s, lines %d-%d, %d events%s' % (g['name'], g['id'], g['s'] + 1, g['e'] + 1, f.n_events(g, own=False),
                                                   ', inactive' if 'inactive' in g['fl'] else ''))
    pth = [x['name'] for x in f.path(g['s'])][:-1]
    if pth: print('Parent groups: ' + ' > '.join(pth))
    sub = [x['name'] for x in f.groups if x['parent'] == g['n']]
    if sub: print('Subgroups: ' + ', '.join(sub))
    who = [(n, i) for n, i in A['activate'] + A['deactivate'] if n == g['name']]
    print('Activation and deactivation references: ' + ('; '.join('%s %s (%d)' % ('+' if (n, i) in A['activate'] else '-', f.gname(f.group_of(i)), i + 1) for n, i in who) or '-'))

    def uniq(items): return list(collections.OrderedDict.fromkeys(n for n, _ in items))
    for n in uniq(r['loop_start']):
        print('Starts loop %s, handled by: %s' % (n, where_list(f, A['loop_on'], n)))
    for n in uniq(r['loop_on']):
        print('Handles loop %s, started by: %s' % (n, where_list(f, A['loop_start'], n)))
    for n in uniq(r['t_fire']):
        print('Schedules timer %s, handled by: %s' % (n, where_list(f, A['t_on'], n)))
    for n in uniq(r['t_on']):
        print('Handles timer %s, scheduled by: %s' % (n, where_list(f, A['t_fire'], n)))
    for k, s in (('activate', 'Activates'), ('deactivate', 'Deactivates')):
        if r[k]: print('%s groups: %s' % (s, ', '.join(uniq(r[k]))))
    if r['write']:
        c = collections.Counter(n for n, _ in r['write'])
        print('Writes: ' + ', '.join('%s×%d' % (n, k) if k > 1 else n for n, k in c.most_common(40)))
    objs = collections.Counter()
    for i in range(g['s'], g['e'] + 1):
        m = ACT_OBJ.match(f.L[i])
        if m: objs[m.group(1).strip()] += 1
    if objs: print('Object actions: ' + ', '.join('%s×%d' % x for x in objs.most_common(20)))


def cmd_find(f, rx, summary=False, maxn=60):
    R = re.compile(rx); hits = collections.OrderedDict(); n = 0
    for i, l in enumerate(f.L):
        if R.search(l):
            hits.setdefault(f.gname(f.group_of(i)), []).append(i); n += 1
    print('%d matches in %d groups' % (n, len(hits)))
    shown = 0
    for g, v in hits.items():
        if summary:
            print('  %-60s %4d  (%s%s)' % (g, len(v), ', '.join(str(x + 1) for x in v[:5]), '…' if len(v) > 5 else '')); continue
        print('== ' + g)
        for i in v:
            if shown >= maxn: print('... (increase -m or use -s for counts)'); return
            print('%d: %s' % (i + 1, f.L[i].strip()[:220])); shown += 1


def cmd_event(f, line, top=False):
    a, b = f.event_bounds(line - 1)
    if top:
        g = f.group_of(a); target = (g['ind'] + 2) if g else 0
        while ind(f.L[a]) > target:
            k = ind(f.L[a]) - 2; j = a - 1
            while j > 0 and not (ind(f.L[j]) == k and f.L[j].lstrip().startswith('* ') and not f.L[j].lstrip().startswith('* End')): j -= 1
            a = j
        a, b = f.event_bounds(a)
    print('Groups: ' + ' > '.join(x['name'] for x in f.path(a)))
    for i in range(a, b + 1): print('%d: %s' % (i + 1, f.L[i]))


def cmd_loop(f, name):
    A = all_scan(f); q = '"%s"' % name
    for k, s in (('loop_start', 'Loop starts'), ('loop_on', 'Loop handlers'), ('t_fire', 'Timer scheduling'), ('t_on', 'Timer handlers')):
        w = where_list(f, A[k], q)
        if w != '-': print('%s: %s' % (s, w))


def cmd_latest(directory='.'):
    d = os.path.expanduser(directory)
    bs = sorted((p for p in glob.glob(os.path.join(d, '*')) if os.path.isfile(p) and p.lower().endswith('.mfa')),
                key=lambda p: (os.path.getmtime(p), p))
    if not bs: sys.exit('No MFA files found in %s' % d)
    src = bs[-1]; out = SRC
    print('Exporting', os.path.basename(src), '->', out)
    subprocess.check_call([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cftool.py'), 'export', src, out])


if __name__ == '__main__':
    a = sys.argv[1:]
    if '--src' in a:
        k = a.index('--src'); SRC = os.path.expanduser(a[k + 1]); del a[k:k + 2]
    def opt(flag, val=False, default=None):
        if flag in a:
            k = a.index(flag)
            if val: v = a[k + 1]; del a[k:k + 2]; return v
            del a[k]; return True
        return default
    if not a or a in (['-h'], ['--help']): print(__doc__); sys.exit(0)
    c = a[0]
    if c == 'latest': cmd_latest(a[1] if len(a) > 1 else '.'); sys.exit(0)
    d = opt('-d', True); m = opt('-m', True); o = opt('-o'); cc = opt('-c'); s = opt('-s')
    f = Frame(a[1])
    if c == 'tree': cmd_tree(f, a[2] if len(a) > 2 else None, int(d) if d else 99)
    elif c == 'show': cmd_show(f, a[2], o, cc, int(m) if m else 0)
    elif c == 'links': cmd_links(f, a[2])
    elif c == 'find': cmd_find(f, a[2], s, int(m) if m else 60)
    elif c == 'event': cmd_event(f, int(a[2]), bool(opt('-p')))
    elif c == 'where': print(' > '.join(x['name'] for x in f.path(int(a[2]) - 1)) or '(outside groups)')
    elif c == 'loop': cmd_loop(f, a[2])
    else: print(__doc__)
