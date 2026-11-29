import sys, json, collections, mfa, cfevents as C
def learn(paths):
    cat = C.Catalog()
    sig = collections.defaultdict(collections.Counter); pad = collections.defaultdict(collections.Counter); f1 = collections.defaultdict(collections.Counter)
    for p in paths:
        app = mfa.load(p)
        for f in app['frames']:
            fr = C.Frame(app, f, cat)
            for b in dict(f['events']['sections'])['Evts']:
                for a in C.parse_event(b)['aces']:
                    sect = 'c' if a['cond'] else 'a'
                    kind = fr.kind_for(a['ot'], a['num'], sect)
                    sig['%s|%s|%d' % (kind, sect, a['num'])][tuple(c for c, _ in a['params'])] += 1
                    if a['cond']: f1['%s|%d' % (kind, a['num'])][a['f1']] += 1
                    for i, (c, d) in enumerate(a['params']):
                        if c in C.EXPR_PARAMS:
                            try: pad['%s|%s|%d|%d|%d' % (kind, sect, a['num'], i, c)][len(C.split_expr(d)[2])] += 1
                            except Exception: pass
    out = {'sig': {k: list(v.most_common(1)[0][0]) for k, v in sig.items()},
           'pad': {k: v.most_common(1)[0][0] for k, v in pad.items() if v.most_common(1)[0][0]},
           'f1': {k: v.most_common(1)[0][0] for k, v in f1.items()}}
    json.dump(out, open('data/learned.json', 'w'), indent=0, sort_keys=True)
    print(len(out['sig']), len(out['pad']), len(out['f1']))
learn(sys.argv[1:])
