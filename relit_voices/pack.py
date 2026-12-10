"""Join generated parts into the clips the game plays.

A pack has either only the characters' quoted speech (pages that are all
narration get no clip), or the narration too, in the narrator's voice.
Each part is trimmed of silence at its ends and
levelled to the same loudness; parts are joined with a short pause.
A clip in overrides/ (hand-picked takes, or someone's own recording
converted to the character's voice) is used instead of the generated one.
"""
import json, os, shutil

import numpy as np
import soundfile as sf

GAP = 0.30          # seconds between parts
TARGET_RMS = 0.08   # about -22 dBFS
PEAK = 0.89         # -1 dBFS


def trim(w, sr, thresh=0.01, pad=0.05):
    loud = np.flatnonzero(np.abs(w) > thresh)
    if not len(loud):
        return w[:0]
    p = int(pad * sr)
    return w[max(0, loud[0] - p):loud[-1] + p]


def level(w):
    rms = np.sqrt(np.mean(w ** 2)) if len(w) else 0
    if rms > 0:
        w = w * (TARGET_RMS / rms)
    peak = np.max(np.abs(w)) if len(w) else 0
    if peak > PEAK:
        w = w * (PEAK / peak)
    return w


def build(job_path, parts_dir, out, overrides=None, narrated=False):
    """Write the game's clips into out (made again only when their takes change).
    -> (clips written, clips still waiting for lines)"""
    job = json.load(open(job_path))
    kinds = ('narr', 'speech') if narrated else ('speech',)
    os.makedirs(out, exist_ok=True)
    try:
        built = json.load(open(os.path.join(out, 'built.json')))
    except (OSError, ValueError):
        built = {}
    if built.get('_kinds') not in (None, list(kinds)):
        built = {}    # switched between with and without narration
    built['_kinds'] = list(kinds)
    made = missing = 0
    for c in job['clips']:
        dst = os.path.join(out, c['file'] + '.ogg')
        # Hand-picked or hand-made clips (overrides/<clip>.ogg) win over generated ones.
        ov = os.path.join(overrides, c['file'] + '.ogg') if overrides else None
        if ov and os.path.exists(ov):
            tag = ['override', os.path.getmtime(ov)]
            if built.get(c['file']) != tag or not os.path.exists(dst):
                shutil.copyfile(ov, dst)
                built[c['file']] = tag
                made += 1
            continue
        use = [p for p in c['parts'] if p['kind'] in kinds]
        if not use:
            continue
        srcs = [os.path.join(parts_dir, p['id'] + '.wav') for p in use]
        ids = [os.path.basename(s) for s in srcs]
        if not all(os.path.exists(s) for s in srcs):
            missing += 1
            if os.path.exists(dst):
                os.remove(dst)    # Made from takes that no longer fit.
            built.pop(c['file'], None)
            continue
        # Up to date, unless a take was redone under the same name (Voice Studio).
        if os.path.exists(dst) and built.get(c['file']) == ids and \
                all(os.path.getmtime(s) <= os.path.getmtime(dst) for s in srcs):
            continue
        pieces, sr = [], None
        for i, (p, s) in enumerate(zip(use, srcs)):
            w, sr = sf.read(s, dtype='float32')
            if w.ndim > 1:
                w = w.mean(axis=1)
            w = level(trim(w, sr))
            if not len(w):
                continue
            if pieces:
                pieces.append(np.zeros(int(max(0.0, gap) * sr), dtype=np.float32))
            pieces.append(w)
            gap = float(p.get('gap_after', GAP))    # the silence after this part
        if not pieces:
            continue
        sf.write(dst, np.concatenate(pieces), sr, format='OGG', subtype='VORBIS')
        built[c['file']] = ids
        made += 1
    json.dump(built, open(os.path.join(out, 'built.json'), 'w'), indent=0)
    return made, missing
