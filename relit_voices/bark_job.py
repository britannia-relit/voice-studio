"""The bark part of the generation job (text floating over characters).

Clips are bark_<hash>@<voice>, found by the engine from the bark's own text
(see Voice_over::bark):
  - each FACE: its own barks (@-strings in its conversation function) and the
    shared townsfolk barks (function 0x92e), in its own voice;
  - the generic voices (m0 m1 f0 f1): the shared barks and the engine's own
    chatter from TEXT.FLX (guards, waiters, lamps, shutters, thieves...).
"""
import json, re, struct, sys
from .usecode import opcode_sizes, functions, decode, cstr, PUSHS
from .packplan import text_hash
from .conv_job import voice_key, part_id

SHARED = 0x92e
GUARDS = 0x18a    # guards' shape function: "Move along!" and the like
GENERIC = ['m0', 'm1', 'f0', 'f1']
# Engine chatter message ranges (shapes/items.h), BG and humans only.
ENGINE = [(0x00, 0x2c), (0x30, 0x36), (0x39, 0x47), (0x48, 0x59), (0x60, 0x7f), (0x85, 0x87), (0x95, 0x9a)]
# The chatter named townsfolk use most (talk, tavern, lamps, shutters, waking
# up): they get it in their own voice, the rest falls back to the generic ones.
NAMED_ENGINE = [(0x00, 0x0f), (0x14, 0x16), (0x1b, 0x28), (0x63, 0x68), (0x71, 0x76), (0x95, 0x9a)]
# (0x00-0x0f: moving aside, and the Fellowship meeting's sermon and replies,
# which are said at night; 0x67-0x68: putting lamps out, new candles.)
COMPANIONS = {1, 2, 3, 4, 5, 7, 8, 9, 10}
HUNGER = [(0x77, 0x7f)]    # Party members asking for food.
NOT_SPEECH = re.compile(r'^(z[-z ]*|arf|bark|meow|moo|hiss|grr+|baa+|oink|neigh|squeak)[.!]*$', re.I)


def tts(raw):
    t = raw.replace('@', '').replace('"', '').replace('^', '').replace('*', ' ').replace('<Avatar>', 'Avatar')
    t = re.sub(r'\s+', ' ', t).strip()
    if '<' in t or not re.search(r'[A-Za-z]{2}', t) or NOT_SPEECH.match(t):
        return None
    return t


def text_flx(path, ranges=ENGINE):
    b = open(path, 'rb').read()
    cnt = struct.unpack_from('<I', b, 0x54)[0]
    def ent(i):
        off, ln = struct.unpack_from('<II', b, 0x80 + 8 * i)
        return b[off:off + ln].split(b'\0')[0].decode('latin1')
    return [ent(0x400 + n) for a, z in ranges for n in range(a, z + 1) if 0x400 + n < cnt]


def build(usecode, opdata, textflx, cast, faces):
    """-> {'voices', 'clips'}"""
    sizes = opcode_sizes(opdata)
    keys = {v: voice_key(s) for v, s in cast.items()}
    strings = {}
    for fid, body in functions(open(usecode, 'rb').read()):
        data, externs, nargs, ins = decode(body, sizes)
        strings[fid] = [s for s in dict.fromkeys(cstr(data, struct.unpack('<H', a)[0]) for _, op, a in ins if op == PUSHS)
                        if s.startswith('@')]
    shared = strings[SHARED]
    engine = text_flx(textflx)
    named_engine = text_flx(textflx, NAMED_ENGINE)
    hunger = text_flx(textflx, HUNGER)
    faces = [f for f in faces if not f.startswith('s')]
    # Townsfolk (NPC numbers under 256) get the shared lines and chatter too;
    # the rest (the Guardian, monsters) only their own.
    plan = [(str(f), strings.get(0x400 + int(f), []) + (shared + named_engine if int(f) < 256 else [])
             + (hunger if int(f) in COMPANIONS else [])) for f in faces]
    plan += [(g, shared + engine + (strings[GUARDS] if g.startswith('m') else [])) for g in GENERIC]
    clips, used = [], set()
    for voice, texts in plan:
        for raw in dict.fromkeys(texts):
            t = tts(raw)
            if not t:
                continue
            used.add(voice)
            clips.append({'file': 'bark_%08x@%s' % (text_hash(raw), voice), 'face': voice, 'raw': raw,
                          'parts': [{'kind': 'speech', 'voice': voice, 'text': t, 'id': part_id(voice, keys[voice], t)}]})
    voices = {v: {'instruct': cast[v]['instruct'], 'ref_text': cast[v]['ref_text'], 'key': keys[v]} for v in sorted(used)}
    return {'voices': voices, 'clips': clips}

