import res, struct, sys, json, pefile
MENUCHK=True
def scan(path):
    s, menus, other = res.strings(path)
    if any(k[0]=='EDIF' for k in other):
        return {'edif': {k[1]: v.decode('utf-8','replace') for k,v in other.items() if k[0]=='EDIF'}}
    b = open(path,'rb').read()
    runs = []
    pos = 0
    found = {}
    for pos in range(0, len(b) - 12, 2):
        menu, sid, code, flags, n = struct.unpack_from('<HHhHH', b, pos)
        if sid not in s or not (0 <= code < 300) or n > 16: continue
        if MENUCHK and not (menu == 0 or 10000 <= menu < 60000): continue
        params = struct.unpack_from('<' + 'H' * (2 * n), b, pos + 10)
        types, titles = params[:n], params[n:]
        if any(t > 2000 for t in types): continue
        if n and not all((t in s) or t == 0 for t in titles): continue
        found[pos] = dict(menu=menu, sid=sid, code=code, flags=flags, types=list(types), titles=[s.get(t, '') for t in titles], text=s[sid], end=pos + 10 + 4 * n)
    # chain runs: entry followed immediately by entry with code+1
    starts = [p for p, e in found.items() if e['code'] == 0]
    tables = []
    for p in sorted(starts):
        run = [found[p]]; q = found[p]['end']
        while q in found and found[q]['code'] == run[-1]['code'] + 1:
            run.append(found[q]); q = found[q]['end']
        if len(run) >= 1: tables.append((p, run))
    return {'tables': tables, 'strings': s}
if __name__ == '__main__':
    r = scan(sys.argv[1])
    if 'edif' in r: print('EDIF', list(r['edif'])[:3]); sys.exit()
    for p, run in r['tables']:
        print(hex(p), len(run), [ (e['code'], e['flags'], e['types'], e['text'][:40]) for e in run[:50]])
