"""Search events, objects, and global values in a cftool export.

  python cfsearch.py TEXT [--src DIR] [-f FRAME] [-c] [-w] [-r] [-e | -o | -g] [-m N]

  -f FRAME      Limit the search to frames whose names contain FRAME.
  -c            Match case.
  -w            Match whole words.
  -r            Interpret TEXT as a regular expression.
  -e / -o / -g  Search events, objects, or globals only.
  -m N          Show at most N matching event lines per frame (default: 300).

Event results include the frame, events.txt line number, entry type, group, and text.
Use --src DIR or CFSRC to select an export directory. The default is builds/Game_src in the tool's parent directory.
"""
import os, re, sys, glob

args = sys.argv[1:]
if args in (['-h'], ['--help']):
    print(__doc__)
    sys.exit(0)
src = os.environ.get('CFSRC', os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'builds', 'Game_src'))
opt = {'f': None, 'c': False, 'w': False, 'r': False, 'only': None, 'm': 300}
words = []
i = 0
while i < len(args):
    a = args[i]
    if a == '--src': src = args[i + 1]; i += 2; continue
    if a == '-f': opt['f'] = args[i + 1]; i += 2; continue
    if a == '-m': opt['m'] = int(args[i + 1]); i += 2; continue
    if a in ('-c', '-w', '-r'): opt[a[1]] = True; i += 1; continue
    if a in ('-e', '-o', '-g'): opt['only'] = a[1]; i += 1; continue
    words.append(a); i += 1
if not words: sys.exit(__doc__)
pat = ' '.join(words) if opt['r'] else re.escape(' '.join(words))
if opt['w']: pat = r'(?<![A-Za-z0-9_])' + pat + r'(?![A-Za-z0-9_])'
rx = re.compile(pat, 0 if opt['c'] else re.I)
GRP = re.compile(r'^(\s*)\* Group \{"(.*)" id (\d+)')
total = 0

if opt['only'] in (None, 'g') and not opt['f']:
    for l in open(os.path.join(src, 'app.txt'), encoding='utf-8'):
        if l.startswith('global') and rx.search(l):
            for item in re.split(r', (?=\d+ )', l.split(':', 1)[1]):
                if rx.search(item): print('Global: %s - %s' % (l.split(':')[0], item.strip())); total += 1

for d in sorted(glob.glob(os.path.join(src, 'frames', '*'))):
    fname = os.path.basename(d)[3:]
    if opt['f'] and opt['f'].lower() not in fname.lower(): continue
    shown = 0
    if opt['only'] in (None, 'o'):
        obj = None
        for l in open(os.path.join(d, 'objects.txt'), encoding='utf-8'):
            l = l.rstrip('\n')
            if l and not l.startswith(' '):
                obj = l.split('   [')[0]
                if rx.search(obj): print('%s, (Object) %s' % (fname, l.strip())); total += 1
                continue
            if not rx.search(l): continue
            kind, body = (l.strip().split(':', 1) + [''])[:2]
            items = re.split(r', (?=\S)', body) if kind in ('values', 'strings', 'flags', 'animations') else [body]
            for it in items:
                if rx.search(it): print('%s, (Object) %s, %s: %s' % (fname, obj, kind, it.strip()[:150])); total += 1
    if opt['only'] in (None, 'e'):
        stack = []
        for n, l in enumerate(open(os.path.join(d, 'events.txt'), encoding='utf-8'), 1):
            l = l.rstrip('\n')
            s = l.lstrip(' '); ind = len(l) - len(s)
            m = GRP.match(l)
            if s.startswith('* End group'):
                while stack and stack[-1][0] >= ind - 2: stack.pop()
            if m:
                while stack and stack[-1][0] >= ind: stack.pop()
            hit = rx.search(l)
            if hit and shown < opt['m']:
                kind = 'group' if m else {'*': 'condition', '+': 'condition', '-': 'action', '/': 'comment'}.get(s[:1], '')
                if ';; off' in l or ';; ' in l and ' off' in l.split(';;')[1]: kind += ' off'
                g = stack[-1][1] if stack else ''
                print('%s, Line #%d, %s [%s]: %s' % (fname, n, kind, g, s[:170])); shown += 1
            if hit: total += 1
            if m: stack.append((ind, m.group(2)))
        if shown >= opt['m']: print('%s: ... showing %d event lines (use -m N to show more)' % (fname, opt['m']))
print('Matches: %d' % total)
