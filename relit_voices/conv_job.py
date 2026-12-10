"""The conversation part of the generation job, from lines.json and the cast.

Takes every page in the given characters' own conversation functions whose
speaker is in the cast.  Quoted speech goes to the speaker's voice, the rest
to the narrator, as separate parts, so packs with and without narration can
be assembled from the same takes.

Each part is named by what it is (its voice's description and its text), so
editing a line or re-casting a voice re-generates exactly the parts that
change and keeps the rest.
"""
import hashlib, json, re, sys
from .packplan import plan


def tts_text(t):
    # '^' capitalises the next letter in U7 text; '@' is a quote in barks.
    t = t.replace('^', '').replace('@', '')
    t = re.sub(r"-([A-Za-z][A-Za-z']*)-", r'\1', t)    # -thou- marks emphasis
    return re.sub(r'\s+', ' ', t).strip()


def say_name(t, drop):
    """The player's name ({NAME}) is spoken as "Avatar", or left out when the
    page already says "Avatar", so the clip doesn't say it twice."""
    if not drop:
        return t.replace('{NAME}', 'Avatar')
    t = re.sub(r',\s*\{NAME\}', '', t)                  # "thyself, Max."
    t = re.sub(r'^\{NAME\}\s*[!,.?]\s*', '', t)          # "Max! If I ..."
    t = re.sub(r'\{NAME\},\s*', '', t)                  # "This is Max, the Avatar"
    t = re.sub(r'\s*\{NAME\}\s*', ' ', t)
    t = re.sub(r'\s+([,.!?])', r'\1', t).strip()
    return t[:1].upper() + t[1:]


def voice_key(spec):
    return hashlib.sha1((spec['instruct'] + '|' + spec['ref_text']).encode()).hexdigest()[:10]


def part_id(voice, key, text):
    return hashlib.sha1(('%s|%s|%s' % (voice, key, text)).encode()).hexdigest()[:16]


def build(data, cast, faces):
    """faces: 'FACE' or 'sFACE' strings (see below). -> {'voices', 'clips'}"""
    lines, calls = data['lines'], data['calls']
    keys = {v: voice_key(spec) for v, spec in cast.items()}
    # FACE: that character's conversation function; sFACE: every page that
    # character speaks, wherever it is (guards talk from shape functions).
    speakers = {int(f[1:]) for f in faces if f.startswith('s')}
    faces = [f for f in faces if not f.startswith('s')]
    funcs = {0x400 + int(f) for f in faces}
    # Pages with no fixed speaker, in functions the characters call (the
    # Fellowship's pitch, shop dialogue): one clip per character, '@face'.
    callers = {}
    for f in faces:
        for callee in calls.get('%04x' % (0x400 + int(f)), []):
            callers.setdefault(int(callee, 16), []).append(int(f))
    # (0x614 shows the text of the Guardian's own recorded speech: not ours.)
    todo = [(c, c['face'], c['file']) for c in plan(lines, lambda ln: (ln['func'] in funcs or ln['face'] in speakers)
                                                    and ln['func'] != 0x614)]
    for c in plan(lines, lambda ln: ln['face'] is None and ln['func'] in callers, shared=True):
        for f in callers[c['func']]:
            todo.append((c, f, '%s@%d' % (c['file'], f)))
    clips, used = [], {'narrator'}
    for c, face, name in todo:
        voice = str(face)
        if voice not in cast:
            print('no voice for face', voice, c['file'], file=sys.stderr)
            continue
        drop = 'Avatar' in ' '.join(p['text'].replace('{NAME}', '') for p in c['parts'])
        parts = []
        for p in c['parts']:
            text = say_name(tts_text(p['text']), drop)
            if not re.search(r'[A-Za-z]', text):
                continue
            v = voice if p['kind'] == 'speech' else 'narrator'
            parts.append({'kind': p['kind'], 'voice': v, 'text': text, 'id': part_id(v, keys[v], text)})
        if parts:
            used.add(voice)
            clips.append({'file': name, 'face': face, 'parts': parts})
    voices = {v: {'instruct': cast[v]['instruct'], 'ref_text': cast[v]['ref_text'], 'key': keys[v]}
              for v in sorted(used)}
    return {'voices': voices, 'clips': clips}
