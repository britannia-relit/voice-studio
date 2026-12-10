"""Where everything lives, and building the job from the player's game.

A workspace (work/ next to the repository unless --work says otherwise):

    cast.json       the cast: each character's voice description and sample line.
                    Starts as a copy of data/cast.json; Voice Studio edits it.
    game.json       where the game's files are (from `extract --game`)
    lines.json      every conversation page, read from the game's USECODE
    job.json        every clip to make, and the parts each one is joined from
    voices/         one sample per voice (<id>_<key>.wav): the auditions that
                    come with the repository, or voices designed in the studio
    parts/          the generated lines (<part id>.wav)
    report.json     what Whisper heard in each part
    studio/         Voice Studio's own files (candidates, takes, checks, log)
    overrides/      <clip>.ogg made by hand, used instead of the generated clip
"""
import json, os, shutil

from . import bark_job, conv_job, usecode
from .conv_job import voice_key

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(REPO, 'data')
AUDITIONS = os.path.join(DATA, 'auditions')

# Companions first, so the voices heard most are ready first; then by NPC
# number (which keeps towns together); the generic townsfolk last.
COMPANIONS = [1, 3, 4, 2, 5, 7, 8, 9, 10]
GENERIC = ('m0', 'm1', 'f0', 'f1')


def read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, indent=1, ascii=True):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(data, f, indent=indent, ensure_ascii=ascii)
    os.replace(tmp, path)


class Work:
    def __init__(self, root=None):
        self.root = os.path.abspath(root or os.environ.get('RELIT_VOICES_WORK') or os.path.join(REPO, 'work'))
        j = lambda *p: os.path.join(self.root, *p)
        self.cast, self.game, self.lines, self.job = j('cast.json'), j('game.json'), j('lines.json'), j('job.json')
        self.voices, self.parts, self.report = j('voices'), j('parts'), j('report.json')
        self.studio, self.overrides = j('studio'), j('overrides')
        self.log = j('generate.log')

    def make(self):
        for d in (self.root, self.voices, self.parts, self.studio, self.overrides):
            os.makedirs(d, exist_ok=True)
        if not os.path.exists(self.cast):
            shutil.copyfile(os.path.join(DATA, 'cast.json'), self.cast)
        return self

    def voice_file(self, v, spec):
        return os.path.join(self.voices, '%s_%s.wav' % (v, spec['key']))


def find_game(path):
    """The game's USECODE, INITGAME.DAT and TEXT.FLX: in path, its STATIC
    folder, or a folder a few levels below (a GOG or Steam install), in any
    letter case."""
    want = {'usecode': None, 'initgame.dat': None, 'text.flx': None}
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise SystemExit('No folder %s' % path)
    best = None
    for here, dirs, files in os.walk(path):
        if here[len(path):].count(os.sep) > 4:
            dirs[:] = []
            continue
        low = {f.lower(): os.path.join(here, f) for f in files}
        if all(k in low for k in want):
            found = {k: low[k] for k in want}
            # Exult's own folders hold a USECODE too (patches, mods): take the
            # one in a STATIC folder over the others.
            if os.path.basename(here).lower() == 'static':
                return found
            best = best or found
    if best:
        return best
    raise SystemExit('Could not find the game in %s: it needs USECODE, INITGAME.DAT and TEXT.FLX (in the '
                     'STATIC folder of Ultima VII: The Black Gate).' % path)


def extract(work, game_dir):
    """Read every line from the game and build the job."""
    work.make()
    files = find_game(game_dir)
    write_json(work.game, files, indent=1)
    print('Game files:', os.path.dirname(files['usecode']))
    lines, barks = usecode.extract(files['usecode'], os.path.join(DATA, 'u7opcodes.data'), files['initgame.dat'],
                                   work.lines)
    print('Read %d conversation pages and %d barks.' % (len(lines), len(barks)))
    return build(work)


def build(work):
    """job.json from lines.json and cast.json (run again after a cast change)."""
    files = read_json(work.game)
    if not files or not os.path.exists(work.lines):
        raise SystemExit('Read the game first:  voices extract --game "<your ULTIMA7 folder>"')
    cast = read_json(work.cast)
    data = read_json(work.lines)
    # The Avatar ("0") has no lines of their own.
    faces = sorted(int(k) for k in cast if k.isdigit() and k != '0')
    conv = conv_job.build(data, cast, [str(f) for f in faces] + ['s%d' % f for f in faces])
    barks = bark_job.build(files['usecode'], os.path.join(DATA, 'u7opcodes.data'), files['text.flx'], cast,
                           [str(f) for f in faces])

    def rank(c):
        face = str(c['face'])
        if face in GENERIC or not face.isdigit():
            return (2, 0, 0, c['file'])
        f = int(face)
        kind = 2 if c['file'].startswith('bark_') else (1 if '@' in c['file'] else 0)
        return (0 if f in COMPANIONS else 1, COMPANIONS.index(f) if f in COMPANIONS else f, kind, c['file'])

    seen, clips = set(), []
    for c in sorted(conv['clips'] + barks['clips'], key=rank):
        if c['file'] not in seen:
            seen.add(c['file'])
            clips.append(c)
    voices = {**conv['voices'], **barks['voices']}
    write_json(work.job, {'voices': voices, 'clips': clips})
    install_auditions(work, voices)
    parts = {p['id'] for c in clips for p in c['parts'] if p['kind'] == 'speech'}
    print('The job: %d clips, %d lines to speak, %d voices.' % (len(clips), len(parts), len(voices)))
    return work


def install_auditions(work, voices):
    """Put the repository's auditions in voices/ (as wav: the models read it),
    for every voice whose description is still the one they were made from."""
    import soundfile as sf
    have = 0
    for v, spec in voices.items():
        dst = work.voice_file(v, spec)
        src = os.path.join(AUDITIONS, '%s_%s.flac' % (v, spec['key']))
        if not os.path.exists(dst) and os.path.exists(src):
            w, sr = sf.read(src, dtype='float32')
            sf.write(dst, w, sr, subtype='PCM_16')
        have += os.path.exists(dst)
    missing = [v for v in voices if not os.path.exists(work.voice_file(v, voices[v]))]
    if missing:
        print('%d voices have no sample yet (they are designed from their description first): %s'
              % (len(missing), ', '.join(sorted(missing)[:12]) + (' ...' if len(missing) > 12 else '')))
    return have


def status(work):
    job = read_json(work.job)
    if not job:
        return None
    parts = {e.name[:-4] for e in os.scandir(work.parts) if e.name.endswith('.wav')} if os.path.isdir(work.parts) else set()
    speech = {p['id'] for c in job['clips'] for p in c['parts'] if p['kind'] == 'speech'}
    narr = {p['id'] for c in job['clips'] for p in c['parts'] if p['kind'] == 'narr'}
    return {'speech': len(speech), 'speech_done': len(speech & parts), 'narr': len(narr), 'narr_done': len(narr & parts)}
