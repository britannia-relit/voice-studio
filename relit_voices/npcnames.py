"""NPC number -> name, from npc.dat inside the game's INITGAME.DAT."""
import struct, sys, json

def flx_entry(path, name):
    b = open(path, 'rb').read()
    cnt = struct.unpack_from('<I', b, 0x54)[0]
    for i in range(cnt):
        off, ln = struct.unpack_from('<II', b, 0x80 + 8 * i)
        if ln and b[off:off + 13].split(b'\0')[0] == name:
            return b[off + 13:off + ln]
    raise KeyError(name)

def skip_ireg(d, p):
    """Skip IREG inventory entries up to the end-of-container marker."""
    while p < len(d):
        n = d[p]; p += 1
        if n in (0, 1):
            return p
        if n == 2:
            p += 2; continue
        e = d[p:p + n]; p += n
        if n == 12 and (e[4] | e[5]):
            p = skip_ireg(d, p)
    return p

def npc_names(initgame):
    d = flx_entry(initgame, b'npc.dat')
    n1, n2 = struct.unpack_from('<HH', d, 0)
    p, names = 4, {}
    for num in range(n1 + n2):
        iflag1 = struct.unpack_from('<H', d, p + 4)[0]
        iflag2 = struct.unpack_from('<H', d, p + 14)[0]
        unused = num > 0 and iflag2 == 0
        name = d[p + 101:p + 117].split(b'\0')[0].decode('latin1')
        names[num] = name
        p += 117
        if iflag1 and not unused:    # as Exult reads the original files
            p = skip_ireg(d, p)
    return names

if __name__ == '__main__':
    print(json.dumps(npc_names(sys.argv[1]), indent=0))
