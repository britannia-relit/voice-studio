"""Extract every spoken conversation line from Black Gate's USECODE.

Each SAY instruction becomes one or more segments (split at '~', where the
engine waits for a click and starts a new text page).  A segment's id is
    FFFF_OOOO_S   function id, offset of the SAY opcode in the function's
                  code, segment number
which is what the engine computes at runtime to find the clip, so the ids stay
valid however the text is later edited.

The speaker is the face the text is drawn under.  The engine draws it under the
most recently shown face, and when a face is removed it falls back to the last
face still on screen; this emulates that along the code in file order (no
branch analysis), so lines in unusual control flow can be misattributed.  The
engine logs the real face with each line it plays, to catch those.

extract(USECODE, u7opcodes.data, INITGAME.DAT, out.json) writes lines.json.
"""
import json, re, struct, sys, collections
from .npcnames import npc_names

ADDSI, PUSHS, PUSHI, PUSH, POP, CALL, ADDSV, SAY = 0x1c, 0x1d, 0x1f, 0x21, 0x12, 0x24, 0x2f, 0x33
CALLIS, CALLI, PUSHITEMREF, PUSHB = 0x38, 0x39, 0x3e, 0x44
I_SHOW_FACE, I_REMOVE_FACE, I_ADD_ANSWER = 0x03, 0x04, 0x05
I_ITEM_SAY = (0x40, 0x7f)
I_BOOK_MODE = 0x55
I_GET_NPC_NAME = 0x27
I_IS_PC_FEMALE = 0x5a
AVATAR_FACE = 356


def opcode_sizes(path):
    data = open(path).read()
    return {int(m.group(1), 16): int(m.group(2))
            for m in re.finditer(r'<0x([0-9a-fA-F]+)>.*?<num_bytes>\s*(\d+)', data, re.S)}


def functions(buf):
    pos = 0
    while pos < len(buf):
        fid, ln = struct.unpack_from('<HH', buf, pos)
        yield fid, buf[pos + 4:pos + 4 + ln]
        pos += 4 + ln


def decode(body, sizes):
    """-> (data segment, externs, [(offset, op, argbytes)])"""
    dlen = struct.unpack_from('<H', body, 0)[0]
    data = body[2:2 + dlen]
    c = 2 + dlen
    nargs, nlocals, next_ = struct.unpack_from('<HHH', body, c)
    c += 6
    externs = list(struct.unpack_from('<%dH' % next_, body, c))
    c += 2 * next_
    code = body[c:]
    ins, i = [], 0
    while i < len(code):
        op = code[i]
        n = sizes.get(op)
        if n is None:
            break
        ins.append((i, op, code[i + 1:i + 1 + n]))
        i += 1 + n
    return data, externs, nargs, ins


def cstr(data, off):
    return data[off:data.index(b'\0', off)].decode('latin1')


def var_source(ins, k, externs, nargs, data, n=None, depth=0):
    """Describe where a local was set: the one the ADDSV at ins[k] appends,
    or local n.  -> (kind, detail); literal strings give ('str', [values])."""
    if n is None:
        n = struct.unpack('<H', ins[k][2])[0]
    strs, other = [], None
    for j in range(k - 1, 0, -1):
        o2, op2, a2 = ins[j]
        if op2 == POP and struct.unpack('<H', a2)[0] == n:
            src = describe(ins, j - 1, externs, nargs, data, depth)
            if src[0] == 'str':
                strs += [v for v in src[1] if v not in strs]
            elif other is None:
                other = src
    if strs:
        # Literal strings: every value the code can put there (e.g. he/she).
        return ('str', strs)
    if other:
        return other
    return ('arg', n) if n < nargs else ('local', n)


def describe(ins, j, externs, nargs, data, depth):
    off, op, arg = ins[j]
    if op == CALL:
        return ('call', '%04x' % externs[struct.unpack('<H', arg)[0]])
    if op in (CALLIS, CALLI):
        intr = struct.unpack_from('<H', arg)[0]
        if intr == I_GET_NPC_NAME and j and ins[j - 1][1] == PUSHI:
            return ('npcname', struct.unpack('<h', ins[j - 1][2])[0])
        return ('intr', '%02x' % intr)
    if op == PUSHS:
        return ('str', [cstr(data, struct.unpack('<H', arg)[0])])
    if op in (PUSHI, PUSHB):
        return ('int', None)
    if op == PUSH and depth < 4:
        return var_source(ins, j, externs, nargs, data, struct.unpack('<H', arg)[0], depth + 1)
    return ('op', '%02x' % op)


AVATAR_NAME = 'Avatar'    # what the clip names hash where the text has the player's name
NAME_SOURCES = {('call', '0908'), ('npcname', -356), ('npcname', 0)}
FIXED = {('call', '0908'): [AVATAR_NAME], ('npcname', -356): [AVATAR_NAME], ('npcname', 0): [AVATAR_NAME],
         ('call', '0909'): ['milord', 'milady']}


def var_values(src, funcs_strings):
    """Possible values of a variable, or None if it is a live value."""
    if src[0] == 'str':
        return src[1]
    if src in FIXED:
        return FIXED[src]
    if src[0] == 'call' and src[1] in funcs_strings:
        return funcs_strings[src[1]]
    return None


QUOTE = re.compile(r'"([^"]*)"?')


def split_parts(text):
    """Split a page into narration and quoted speech."""
    parts, pos = [], 0
    for m in QUOTE.finditer(text):
        if m.start() > pos and text[pos:m.start()].strip():
            parts.append({'kind': 'narr', 'text': text[pos:m.start()].strip()})
        if m.group(1).strip():
            parts.append({'kind': 'speech', 'text': m.group(1).strip()})
        pos = m.end()
    if text[pos:].strip():
        parts.append({'kind': 'narr', 'text': text[pos:].strip()})
    return parts


def extract(usecode, opdata, initgame, out):
    sizes = opcode_sizes(opdata)
    names = npc_names(initgame)
    lines, barks = [], []
    funcs = [(fid, decode(body, sizes)) for fid, body in functions(open(usecode, 'rb').read())]
    funcs_strings = string_functions(funcs)
    calls = {'%04x' % fid: sorted({'%04x' % externs[struct.unpack('<H', a)[0]] for _, op, a in ins if op == CALL})
             for fid, (data, externs, nargs, ins) in funcs}
    for fid, (data, externs, nargs, ins) in funcs:
        owner = fid - 0x400 if 0x400 <= fid < 0x400 + len(names) else None
        faces, cur = [], None          # faces on screen, face text goes to
        pieces, vars_ = [], []
        book = False
        for k, (off, op, arg) in enumerate(ins):
            if op == ADDSI:
                pieces.append(cstr(data, struct.unpack('<H', arg)[0]))
            elif op == ADDSV:
                src = var_source(ins, k, externs, nargs, data)
                vars_.append(src)
                pieces.append('{%d}' % (len(vars_) - 1))
            elif op == SAY:
                text = ''.join(pieces)
                pieces = []
                if book or not text.strip():
                    vars_ = []
                    continue
                pages = [p for p in re.split(r'~~?', text)]
                for s, page in enumerate(pages):
                    clean = page.replace('*', ' ').strip()
                    if not clean:
                        continue
                    used = [int(v) for v in re.findall(r'\{(\d+)\}', clean)]
                    lines.append({
                        'id': '%04x_%04x_%d' % (fid, off, s),
                        'vars': {str(v): list(vars_[v]) for v in used},
                        'func': fid, 'off': off, 'seg': s,
                        'face': cur,
                        'owner': owner,
                        'text': clean,
                        'parts': split_parts(clean),
                    })
                vars_ = []
            elif op in (CALLIS, CALLI):
                intr = struct.unpack_from('<H', arg)[0]
                prev = ins[k - 2:k]
                if intr == I_SHOW_FACE:
                    face = face_arg(prev, owner)
                    if face is not None:
                        if face not in faces:
                            faces.append(face)
                        cur = face
                elif intr == I_REMOVE_FACE:
                    face = face_arg(prev, owner)
                    if face in faces:
                        faces.remove(face)
                        if cur == face:
                            cur = faces[-1] if faces else None
                elif intr == I_BOOK_MODE:
                    book = True
                elif intr in I_ITEM_SAY:
                    for o2, op2, a2 in ins[max(0, k - 3):k]:
                        if op2 == PUSHS:
                            barks.append({'func': fid, 'off': o2, 'owner': owner,
                                          'text': cstr(data, struct.unpack('<H', a2)[0])})
    for ln in lines:
        ln['speaker'] = face_name(ln['face'], names)
        add_variants(ln, funcs_strings)
    json.dump({'lines': lines, 'barks': barks, 'npc_names': names, 'calls': calls}, open(out, 'w'), indent=0)
    return lines, barks


def string_functions(funcs):
    """Functions that just return one of a few literal strings (milord or
    milady, a random insult): function id -> the strings."""
    out = {}
    for fid, (data, externs, nargs, ins) in funcs:
        ops = {op for _, op, _ in ins}
        strs = [s.decode('latin1') for s in data.split(b'\0') if s]
        if 0x2d in ops and not ops & {SAY, ADDSI, ADDSV, 0x09} and 0 < len(strs) <= 8:
            out['%04x' % fid] = strs
    return out


def add_variants(ln, funcs_strings, cap=16):
    """Every text the page can show, with the player's name as 'Avatar'.
    Pages with a live value (gold, prices) get live=True instead."""
    import itertools
    keys = sorted(ln['vars'], key=int)
    values = []
    for k in keys:
        v = var_values(tuple(ln['vars'][k]), funcs_strings)
        if v is None:
            ln['live'] = True
            return
        values.append(v)
    texts, speak = [], []
    for combo in itertools.product(*values):
        t = s = ln['text']
        for k, v in zip(keys, combo):
            t = t.replace('{%s}' % k, v)
            # What to say: the player's name stays a placeholder (see conv_job.say_name).
            is_name = ln['vars'][k][0] != 'str' and tuple(ln['vars'][k]) in NAME_SOURCES
            s = s.replace('{%s}' % k, '{NAME}' if is_name else v)
        texts.append(t)
        speak.append(s)
    if keys:
        ln['variants'] = texts[:cap]
        ln['speak'] = speak[:cap]


def face_arg(prev, owner):
    """Face shown by show/remove_npc_face, from the two pushes before it."""
    for off, op, arg in reversed(prev):
        if op == PUSHITEMREF:
            return owner
        if op == PUSHI:
            v = struct.unpack('<h', arg)[0]
            if v < 0 or v == AVATAR_FACE:
                return abs(v)
    return None


def face_name(face, names):
    if face is None:
        return None
    if face == AVATAR_FACE or face == 0:
        return 'Avatar'
    return names.get(face, 'face%d' % face).replace('_', ' ')

