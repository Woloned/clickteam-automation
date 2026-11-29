import struct, sys
def rsrc_strings(path):
    b = open(path, 'rb').read()
    pe = struct.unpack_from('<I', b, 0x3c)[0]
    nsec = struct.unpack_from('<H', b, pe + 6)[0]; optsz = struct.unpack_from('<H', b, pe + 20)[0]
    opt = pe + 24; magic = struct.unpack_from('<H', b, opt)[0]
    dd = opt + (96 if magic == 0x10b else 112)
    rva, size = struct.unpack_from('<II', b, dd + 2 * 8)
    secs = []
    so = opt + optsz
    for i in range(nsec):
        name, vsize, va, rawsize, rawptr = struct.unpack_from('<8sIIII', b, so + i * 40)
        secs.append((va, max(vsize, rawsize), rawptr))
    def off(r):
        for va, sz, raw in secs:
            if va <= r < va + sz: return r - va + raw
    base = off(rva)
    def dirents(o):
        nn, ni = struct.unpack_from('<HH', b, o + 12)
        for i in range(nn + ni):
            nid, data = struct.unpack_from('<II', b, o + 16 + i * 8)
            yield nid, data
    out = {}
    for tid, td in dirents(base):
        if tid != 6: continue
        for nid, nd in dirents(base + (td & 0x7fffffff)):
            for lid, ld in dirents(base + (nd & 0x7fffffff)):
                drva, dsz = struct.unpack_from('<II', b, base + ld)
                p = off(drva)
                for i in range(16):
                    n = struct.unpack_from('<H', b, p)[0]; p += 2
                    s = b[p:p + n * 2].decode('utf-16le', 'replace'); p += n * 2
                    if s: out[(nid - 1) * 16 + i] = s
    return out
if __name__ == '__main__':
    s = rsrc_strings(sys.argv[1])
    for k in sorted(s):
        if 1400 <= k < 1900: print(k, repr(s[k]))
