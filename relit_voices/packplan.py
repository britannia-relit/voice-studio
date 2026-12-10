"""Which clip files a voice pack needs, named the way the engine looks them up
(see usecode/voiceover.h in Britannia Relit).

    plan(lines, select)  -> [{'file', 'id', 'face', 'text', 'parts'}]

'text' is the page as shown (with the player's name as Avatar); 'parts' are
what to say, where '{NAME}' stands for the player's name.
"""
import re


def norm(text):
    return re.sub(r'\s+', ' ', text.replace('*', ' ')).strip()


def text_hash(text):
    """FNV-1a of the page text, as Voice_over::text_hash computes it."""
    h = 2166136261
    for c in norm(text).encode('latin1'):
        h = ((h ^ c) * 16777619) & 0xffffffff
    return h


def split_parts(text):
    parts, pos = [], 0
    for m in re.finditer(r'"([^"]*)"?', text):
        if text[pos:m.start()].strip():
            parts.append({'kind': 'narr', 'text': text[pos:m.start()].strip()})
        if m.group(1).strip():
            parts.append({'kind': 'speech', 'text': m.group(1).strip()})
        pos = m.end()
    if text[pos:].strip():
        parts.append({'kind': 'narr', 'text': text[pos:].strip()})
    return parts


def plan(lines, select=lambda ln: True, shared=False):
    """shared: also pages with no fixed speaker (face None), in functions
    several characters call."""
    out = []
    for ln in lines:
        if not select(ln) or ln.get('live') or (ln['face'] is None and not shared):
            continue
        if 'variants' in ln:
            for t, say in zip(ln['variants'], ln.get('speak', ln['variants'])):
                out.append({'file': '%s_%08x' % (ln['id'], text_hash(t)), 'id': ln['id'], 'func': ln['func'],
                            'face': ln['face'], 'text': norm(t), 'parts': split_parts(norm(say))})
        else:
            out.append({'file': ln['id'], 'id': ln['id'], 'func': ln['func'], 'face': ln['face'],
                        'text': norm(ln['text']), 'parts': split_parts(norm(ln['text']))})
    return out
