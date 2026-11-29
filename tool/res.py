import pefile, struct, json, sys
def strings(path):
    pe = pefile.PE(path, fast_load=True); pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_RESOURCE']])
    out = {}; menus = {}; other = {}
    if not hasattr(pe, 'DIRECTORY_ENTRY_RESOURCE'): return out, menus, other
    for typ in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        for name in typ.directory.entries:
            for lang in name.directory.entries:
                d = lang.data.struct; data = pe.get_data(d.OffsetToData, d.Size)
                if typ.id == 6:
                    p = 0
                    for i in range(16):
                        n = struct.unpack_from('<H', data, p)[0]; p += 2
                        s = data[p:p + n * 2].decode('utf-16le', 'replace'); p += n * 2
                        if s: out[(name.id - 1) * 16 + i] = s
                elif typ.id == 4: menus[name.id] = data
                else: other[(str(typ.name or typ.id), str(name.name or name.id))] = data
    return out, menus, other
if __name__ == '__main__':
    s, mn, o = strings(sys.argv[1]); print(len(s), len(mn), list(o.keys())[:40])
