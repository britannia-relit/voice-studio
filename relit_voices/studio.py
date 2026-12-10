"""Britannia Relit Voice Studio: the voice-over work in a browser app. Hear and
change the cast, design a character's voice and check that it is the right
gender, hear and redo single lines, try any text in a voice, run the
generator and build the voice pack.

    voices studio [--port 7860] [--no-browser] [--listen]

Serves http://127.0.0.1:7860. It works on the work folder (cast.json,
job.json, voices/, parts/, report.json) and names everything the way the
generator does. Its own files (candidates, takes, gender checks, backups,
log) are in work/studio/.
"""
import gc, html, json, os, random, re, shutil, socket, subprocess, sys, threading, time, urllib.parse, warnings, \
    webbrowser

os.environ.setdefault('GRADIO_ANALYTICS_ENABLED', 'False')
warnings.filterwarnings('ignore', message='.*HTTP_422.*')    # Starlette, once per request

import numpy as np
import psutil
import soundfile as sf
import torch
import gradio as gr

from . import device
from .conv_job import part_id as _part_id, voice_key as _voice_key
from .generate import BASE, DESIGN, asr_kwargs, load, load_asr, resample, wer, words
from .workspace import read_json, write_json

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
WORK = None
ROOT = STUDIO = VOICES = PARTS = REPORT = CAST = JOB = RUN_LOG = CHECKS = SETTINGS = None


def init(work):
    """Point the studio at a work folder."""
    global WORK, ROOT, STUDIO, VOICES, PARTS, REPORT, CAST, JOB, RUN_LOG, CHECKS, SETTINGS, D, G
    WORK = work.make()
    ROOT, STUDIO, VOICES, PARTS = work.root, work.studio, work.voices, work.parts
    REPORT, CAST, JOB, RUN_LOG = work.report, work.cast, work.job, work.log
    CHECKS, SETTINGS = os.path.join(STUDIO, 'checks.json'), os.path.join(STUDIO, 'settings.json')
    D, G = Data(), GPU()
    device.default_batch(), device.asr_model(), device.asr_device()    # before any model takes memory


# VoiceDesign often makes a woman out of a man's description; leading with this helps.
LEAD = {'M': "Male speaker, clearly a grown man's voice: ", 'F': "Female speaker, clearly a woman's voice: "}
LIMIT = {'M': 175, 'F': 180}    # Hz: a man below, a woman above
SURE = 80                       # % the gender check must be sure
SLOTS, TAKE_SLOTS = 12, 6
UNSURE = 0.15                   # Whisper heard more than this share of words wrong
CLAP_TEXTS = ['a man speaking', 'an old man speaking', 'a boy speaking',
              'a woman speaking', 'an old woman speaking', 'a girl speaking']


def voice_key(instruct, ref_text):    # as the job names voices and parts
    return _voice_key({'instruct': instruct, 'ref_text': ref_text})


def part_id(voice, key, text):
    return _part_id(voice, key, text)


def unsure(r):
    """A report entry Whisper heard wrong, or could not check."""
    return bool(r) and (r.get('wer') is None or r['wer'] > UNSURE)


def strip_lead(instruct):
    return re.sub(r"^(Male|Female) speaker, clearly a [^:]*:\s*", '', instruct)


def guess_gender(instruct):
    t = instruct.lower()
    if t.startswith(('male speaker', 'female speaker')):
        return 'F' if t.startswith('female') else 'M'
    his, her = re.search(r'\bin his\b', t), re.search(r'\bin her\b', t)    # "in her fifties"
    if bool(his) != bool(her):
        return 'M' if his else 'F'
    fem = len(re.findall(r'\b(woman|women|female|girl|lady|she|her|mother|wife|matron|maiden|grandmother|crone|'
                         r'widow|queen|princess)\b', t))
    mal = len(re.findall(r'\b(man|men|male|boy|he|his|him|father|husband|lad|gentleman|grandfather|king|prince|'
                         r'fellow)\b', t))
    return 'F' if fem > mal else 'M' if mal > fem else '?'


def is_child(instruct):
    return bool(re.search(r"\b(child|children|boy|girl|toddler|baby|kid)\b", instruct.lower()))


def pitch(w, sr):
    """Median pitch (Hz) of the voiced, louder frames; 0 if none."""
    n, hop = int(0.04 * sr), int(0.01 * sr)
    lo, hi = int(sr / 400), int(sr / 70)
    level = np.sqrt(np.mean(w ** 2))
    out = []
    for i in range(0, len(w) - n, hop):
        f = w[i:i + n] - w[i:i + n].mean()
        if np.sqrt(np.mean(f ** 2)) < level * 0.7:
            continue
        spec = np.fft.rfft(f, 2 * n)
        ac = np.fft.irfft(spec * np.conj(spec))[:n]
        if ac[0] <= 0:
            continue
        k = lo + np.argmax(ac[lo:hi])
        if ac[k] / ac[0] > 0.5:
            out.append(sr / k)
    return int(np.median(out)) if out else 0


def passes(want, man, hz, sure, limit):
    if want == 'F':
        return man <= 1 - sure / 100 and hz > limit
    return man >= sure / 100 and 0 < hz < limit


def sounds_like(man):
    return 'a man (%d%% sure)' % round(100 * man) if man >= 0.5 else 'a woman (%d%% sure)' % round(100 * (1 - man))


def gender_word(g, child=False):
    return {'M': 'a boy' if child else 'a man', 'F': 'a girl' if child else 'a woman'}.get(
        g, 'not clear from the description')


class Data:
    """cast.json, job.json and what is on disk; re-read when they change."""

    def __init__(self):
        self.stamp = self.report_stamp = None
        self.parts_at = 0
        self.refresh()

    def refresh(self):
        stamp = (os.path.getmtime(CAST), os.path.getmtime(JOB))
        if stamp != self.stamp:
            self.cast = read_json(CAST, {})
            self.job = read_json(JOB, {'voices': {}, 'clips': []})
            self.lines = {}
            for c in self.job['clips']:
                for p in c['parts']:
                    if p.get('kind', 'speech') == 'speech':
                        self.lines.setdefault(p['voice'], []).append((c['file'], p))
            self.stamp = stamp
        if time.time() - self.parts_at > 4:
            self.parts = {e.name[:-4] for e in os.scandir(PARTS) if e.name.endswith('.wav')}
            self.parts_at = time.time()
        rs = os.path.getmtime(REPORT) if os.path.exists(REPORT) else None
        if rs != self.report_stamp:
            self.report, self.report_stamp = read_json(REPORT, {}), rs
        self.checks = read_json(CHECKS, {})
        return self

    def name(self, v):
        return self.cast.get(v, {}).get('name', v)

    def voices(self):
        return sorted(self.lines, key=lambda v: (self.name(v).lower(), v))

    def choices(self):
        return [('%s (%s)' % (self.name(v), v), v) for v in self.voices()]

    def spec(self, v):
        return self.job['voices'][v]

    def voice_file(self, v):
        return os.path.join(VOICES, '%s_%s.wav' % (v, self.spec(v)['key']))

    def want(self, v):
        return self.checks.get(v, {}).get('want') or guess_gender(self.spec(v)['instruct'])

    def child(self, v):
        return is_child(self.spec(v)['instruct'])

    def check(self, v):
        """The gender check of this character's current voice, if there is one."""
        c = self.checks.get(v)
        return c if c and c.get('file') == os.path.basename(self.voice_file(v)) and 'man' in c else None

    def missing(self, v):
        return len({p['id'] for _, p in self.lines[v] if p['id'] not in self.parts})


class GPU:
    """The models, loaded when first needed; one task on the GPU at a time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.m, self.prompts = {}, {}

    # Models used together. On a smaller card only one pair stays loaded.
    PAIR = {'design': 0, 'clap': 0, 'base': 1, 'asr': 1}

    def get(self, name):
        if name not in self.m:
            if device.memory_gb() < 20 and any(self.PAIR[k] != self.PAIR[name] for k in self.m):
                for k in [k for k in self.m if self.PAIR[k] != self.PAIR[name]]:
                    del self.m[k]
                if 'base' not in self.m:
                    self.prompts.clear()
                gc.collect()
                device.empty_cache()
            if name == 'design':
                self.m[name] = load(DESIGN)
            elif name == 'base':
                self.m[name] = load(BASE)
            elif name == 'asr':
                self.m[name] = load_asr()
            elif name == 'clap':
                from transformers import ClapModel, ClapProcessor
                clap = ClapModel.from_pretrained('laion/larger_clap_general').to(device.device()).eval()
                proc = ClapProcessor.from_pretrained('laion/larger_clap_general')
                with torch.no_grad():
                    te = clap.get_text_features(**proc(text=CLAP_TEXTS, return_tensors='pt',
                                                       padding=True).to(device.device()))
                self.m[name] = (clap, proc, torch.nn.functional.normalize(te, dim=-1), clap.logit_scale_a.exp())
        return self.m[name]

    def prompt(self, v, path, ref_text):
        if (v, path) not in self.prompts:
            self.prompts[(v, path)] = self.get('base').create_voice_clone_prompt(
                ref_audio=path, ref_text=ref_text, x_vector_only_mode=False)[0]
        return self.prompts[(v, path)]

    def unload(self):
        self.m.clear()
        self.prompts.clear()
        gc.collect()
        device.empty_cache()


D = G = None


def measure(w, sr):
    """(how sure CLAP is that it is a man, pitch in Hz)."""
    w = np.asarray(w, dtype=np.float32)
    if w.ndim > 1:
        w = w.mean(1)
    clap, proc, te, scale = G.get('clap')
    w48 = np.interp(np.linspace(0, len(w) - 1, int(len(w) * 48000 / sr)), np.arange(len(w)), w).astype(np.float32)
    with torch.no_grad():
        ae = clap.get_audio_features(**proc(audio=[w48], sampling_rate=48000,
                                            return_tensors='pt').to(device.device()))
        p = torch.softmax(scale * (torch.nn.functional.normalize(ae, dim=-1) @ te.T)[0], 0).tolist()
    return round(sum(p[:3]), 3), pitch(w, sr)


def hear(w, sr, timestamps=False):
    kw = asr_kwargs()
    if timestamps:
        kw['return_timestamps'] = 'word'
    if len(w) > 29 * sr:
        kw['chunk_length_s'] = 30
    return G.get('asr')({'raw': resample(w, sr), 'sampling_rate': 16000}, **kw)


def cut_line(w, sr, line, carrier):
    """The line's words out of a take of the longer carrier sentence (Whisper's
    word timings), with the breath after them; None if they can't be found."""
    r = hear(w, sr, timestamps=True)
    chunks = [(re.sub(r"[^a-z0-9']", '', c['text'].lower().replace('’', "'")), c['timestamp']) for c in r['chunks']]
    heard, keep, said = [c[0] for c in chunks], words(line), words(carrier)
    at = next((j for j in range(len(heard) - len(keep) + 1) if heard[j:j + len(keep)] == keep), None)
    if at is None and len(heard) == len(said):    # Whisper spelled it differently ("Hmm" for "Mmmm")
        at = next((j for j in range(len(said) - len(keep) + 1) if said[j:j + len(keep)] == keep), None)
    if at is None:
        return None
    start = chunks[at][1][0]
    end = chunks[at + len(keep) - 1][1][1] or len(w) / sr
    nxt = chunks[at + len(keep)][1][0] if at + len(keep) < len(chunks) else len(w) / sr
    seg = w[int(max(0.0, start - 0.04) * sr):int(min(nxt, end + 0.45) * sr)].copy()
    if len(seg) < int(0.15 * sr):
        return None
    f = min(len(seg) // 4, int(0.06 * sr))
    seg[:int(0.01 * sr)] *= np.linspace(0, 1, int(0.01 * sr))
    seg[-f:] *= np.linspace(1, 0, f)
    return seg


# The generator runs as its own process (also when started with `voices generate`).

def gen_procs():
    out = []
    for p in psutil.process_iter(['pid', 'cmdline']):
        try:
            cl = p.info['cmdline'] or []
        except psutil.Error:
            continue
        if any('relit_voices' in c or c.endswith(('voices', 'voices.cmd', 'relit-voices', 'relit-voices.exe'))
               for c in cl[:3]) and 'generate' in cl or any(c.endswith('generate.py') for c in cl[:3]):
            if p.pid != os.getpid():
                out.append(p)
    return out


def gpu_free():
    if gen_procs():
        raise gr.Error('The generator is using the GPU. Wait until it finishes, or stop it on the Generate tab.')


def run_state():
    tail = ''
    try:
        with open(RUN_LOG, 'rb') as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 300000))
            tail = f.read().decode('utf-8', 'replace')
    except OSError:
        pass
    total = done = secs = code = None
    shown = []
    for ln in tail.replace('\r', '\n').split('\n'):
        s = ln.strip()
        if m := re.match(r'(\d+) parts to generate', s):
            total, done, secs = int(m.group(1)), 0, 0
        elif m := re.match(r'(\d+)/(\d+)\s+(\d+)s$', s):
            done, total, secs = int(m.group(1)), int(m.group(2)), int(m.group(3))
        elif m := re.match(r'EXIT (-?\d+)', s):
            code = int(m.group(1))
        if s and not re.search(r'warn|deprecat|Fetching|it/s\]|pad_token_id|SoX|sox|path variables|operable program|'
                               r'sequentially|Device set|flash-attn|proceed here|double-check|^\W*$', s, re.I):
            shown.append(s)
    return {'running': bool(gen_procs()), 'total': total, 'done': done, 'secs': secs, 'exit': code,
            'log': '\n'.join(shown[-12:])}    # what the box shows, newest last


def gpu_reading():
    if device.kind() != 'cuda':
        return device.name()
    try:
        r = subprocess.run(['nvidia-smi', '--query-gpu=utilization.gpu,memory.used,memory.total,power.draw,'
                            'temperature.gpu', '--format=csv,noheader,nounits'],
                           capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW)
        u, mu, mt, pw, t = [x.strip() for x in r.stdout.strip().split(',')]
        return 'GPU %s%% · %.1f of %.0f GB · %.0f W · %s °C' % (u, float(mu) / 1024, float(mt) / 1024, float(pw), t)
    except Exception:
        return 'GPU: no reading'


def minutes(s):
    return 'under a minute' if s < 60 else 'about %d min' % round(s / 60) if s < 5400 else \
        'about %.1f h' % (s / 3600)


def run_summary(st):
    if st['running']:
        if st['total'] is None:
            return 'Generator starting (loading the models)'
        if not st['done']:
            return 'Generator: 0 of %d lines' % st['total']
        left = st['secs'] / st['done'] * (st['total'] - st['done'])
        return 'Generator: %d of %d lines, %s left' % (st['done'], st['total'], minutes(left))
    if st['exit'] is not None:
        return 'Generator: finished' if st['exit'] == 0 else 'Generator: stopped with an error (see the log)'
    if st['total'] is not None:
        return 'Generator: stopped at %d of %d lines' % (st['done'] or 0, st['total'])
    return 'Generator: idle'


def pack_dir():
    return read_json(SETTINGS, {}).get('pack') or os.path.join(ROOT, 'pack')


def start_run(voices, batch):
    """Run the generator on the lines not made yet (of these characters, or all)."""
    if gen_procs():
        raise gr.Error('The generator is already running.')
    D.refresh()
    sel = set(voices) if voices else None
    clips = [c for c in D.job['clips']
             if any(p.get('kind', 'speech') == 'speech' and p['id'] not in D.parts and
                    (sel is None or p['voice'] in sel) for p in c['parts'])]
    if not clips:
        raise gr.Error('Every line of %s is made already.' % ('them' if sel else 'the game'))
    used = {p['voice'] for c in clips for p in c['parts'] if p.get('kind', 'speech') == 'speech'}
    # The generator would design a missing voice from the description alone, unchecked.
    no_voice = sorted(D.name(v) for v in used if not os.path.exists(D.voice_file(v)))
    if no_voice:
        raise gr.Error('No voice yet for %s. Design one on the Character tab first.' % ', '.join(no_voice))
    with G.lock:
        G.unload()    # the generator needs the memory
    cmd = [sys.executable, '-m', 'relit_voices', '--work', ROOT, 'generate', '--to', pack_dir()]
    if sel:
        cmd += ['--voices', ','.join(sorted(sel))]
    if batch:
        cmd += ['--batch', str(int(batch))]
    log = open(RUN_LOG, 'w', encoding='utf-8')
    kw = {'creationflags': NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else \
        {'start_new_session': True}
    subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                     env={**os.environ, 'PYTHONUNBUFFERED': '1'}, **kw)
    n = len({p['id'] for c in clips for p in c['parts'] if p.get('kind', 'speech') == 'speech'
             and p['id'] not in D.parts})
    gr.Info('Started: %d lines to make.' % n)


def build_pack(folder):
    from .pack import build
    folder = os.path.abspath(os.path.expanduser((folder or '').strip() or pack_dir()))
    settings = read_json(SETTINGS, {})
    settings['pack'] = folder
    write_json(SETTINGS, settings)
    made, missing = build(JOB, PARTS, folder, WORK.overrides)
    n = sum(1 for f in os.listdir(folder) if f.endswith('.ogg'))
    return ('**%d clips** in `%s` (%d new%s). In the game, choose this folder for Voices on the first-start '
            'screen, or with FOLDERS in the main menu.' % (n, folder, made, ', %d waiting for lines not made yet' % missing
                                              if missing else ''))


def stop_run():
    procs = gen_procs()
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    gr.Info('Stopped. Finished lines are kept.' if procs else 'The generator was not running.')


# Changing a character's voice: cast.json, job.json and the voice file.

def backup():
    d = os.path.join(STUDIO, 'backups')
    os.makedirs(d, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    shutil.copyfile(CAST, os.path.join(d, stamp + '_cast.json'))
    shutil.copyfile(JOB, os.path.join(d, stamp + '_job.json'))
    old = sorted(os.listdir(d))
    for f in old[:-40]:    # the last 20 changes
        os.remove(os.path.join(d, f))


def set_voice(v, instruct, ref_text, wav, man, hz, want):
    key = voice_key(instruct, ref_text)
    shutil.copyfile(wav, os.path.join(VOICES, '%s_%s.wav' % (v, key)))
    backup()
    cast, job = read_json(CAST, {}), read_json(JOB, None)
    entry = cast.setdefault(v, {'name': v})
    entry['instruct'], entry['ref_text'] = instruct, ref_text
    job['voices'][v] = {'instruct': instruct, 'ref_text': ref_text, 'key': key}
    for c in job['clips']:    # every line of the character gets the new voice's name
        for p in c['parts']:
            if p['voice'] == v:
                p['id'] = part_id(v, key, p['text'])
    write_json(CAST, cast, indent=2, ascii=False)
    write_json(JOB, job, indent=1)
    checks = read_json(CHECKS, {})
    checks[v] = {'file': '%s_%s.wav' % (v, key), 'man': man, 'hz': hz, 'want': want}
    write_json(CHECKS, checks)
    D.refresh()


def check_voice(v, checks):
    path = D.voice_file(v)
    w, sr = sf.read(path, dtype='float32')
    man, hz = measure(w, sr)
    c = checks.setdefault(v, {})
    c.update(file=os.path.basename(path), man=man, hz=hz)


def keep_part(pid, take):
    shutil.copyfile(take['file'], os.path.join(PARTS, pid + '.wav'))
    report = read_json(REPORT, {})
    report[pid + '.wav'] = {'wer': take['wer'], 'tries': 1, 'heard': take['heard'], 'seconds': take['seconds']}
    write_json(REPORT, report, indent=0)
    D.parts.add(pid)    # (the pack rebuilds a clip when one of its takes is newer)


def latest_path(v):
    return os.path.join(STUDIO, 'candidates', v, 'latest.json')


# What the pages show.

CAST_HEADERS = ['Character', 'Id', 'Cast as', 'Voice sounds like', 'Pitch', 'Lines made', 'Note']


def cast_note(want, chk, child=False):
    """CLAP decides (the pitch tracker reads some deep men an octave up); a
    woman under 175 Hz is borderline too. Children: CLAP can't tell."""
    if not chk:
        return 'not checked'
    if child or want not in ('M', 'F'):
        return ''
    side = chk['man'] if want == 'M' else 1 - chk['man']
    if side < 0.5:
        return '⚠ wrong gender?'
    if side < 0.65 or want == 'F' and chk['hz'] <= 175:
        return 'borderline'
    return ''


def cast_rows(query='', only=False):
    D.refresh()
    q = (query or '').strip().lower()
    rows = []
    for v in D.voices():
        if q and q not in D.name(v).lower() and q != v.lower():
            continue
        want, chk, child = D.want(v), D.check(v), D.child(v)
        note = cast_note(want, chk, child)
        n = len({p['id'] for _, p in D.lines[v]})
        made = n - D.missing(v)
        if made < n:
            note = (note + ' · ' if note else '') + '%d not made' % (n - made)
        if only and not note:
            continue
        rows.append([D.name(v), v, gender_word(want, child)[2:] if want in ('M', 'F') else '?',
                     sounds_like(chk['man']) if chk else '', '%d Hz' % chk['hz'] if chk else '',
                     '%d of %d' % (made, n), note])
    return rows


def summary_md(v):
    n = len({p['id'] for _, p in D.lines[v]})
    miss = D.missing(v)
    made = 'all made' if not miss else '%d not made yet' % miss
    return '### %s\nVoice `%s` · cast as %s · %d lines, %s' % (D.name(v), v, gender_word(D.want(v), D.child(v)),
                                                              n, made)


def check_md(want, chk, child=False):
    if not chk:
        return 'Gender not checked yet.'
    text = 'Sounds like **%s**, %d Hz.' % (sounds_like(chk['man']), chk['hz'])
    if want not in ('M', 'F'):
        return text
    if child:
        return text + ' (A child: the check can\'t tell boys from girls; trust your ears.)'
    note = cast_note(want, chk)
    if not note:
        return text + ' ✓ Matches the casting.'
    if note == 'borderline':
        return text + ' Borderline: listen, and design a clearer one if it bothers you.'
    return text + ' ⚠ The character is cast as %s.' % gender_word(want)


LINE_HEADERS = ['#', 'Line', 'Made', 'Whisper heard']


def line_rows(v, show='All'):
    rows = []
    for i, (clip, p) in enumerate(D.lines.get(v, [])):
        made = p['id'] in D.parts
        r = D.report.get(p['id'] + '.wav') if made else None
        bad = unsure(r)
        if show == 'Not made yet' and made or show == 'Whisper unsure' and not bad:
            continue
        heard = '' if not r else 'not checked' if r.get('wer') is None else 'the same' if r['wer'] == 0 else \
            '%s (%d%% off)' % (r['heard'], round(100 * r['wer']))
        rows.append([i + 1, p['text'], '✓' if made else '—', heard])
    return rows


def take_note_text(t):
    if t.get('missing'):
        return 'The line could not be found in this take.'
    return '✓ Whisper heard it right' if t['wer'] <= 0.15 else '⚠ Whisper heard: “%s”' % t['heard']


def file_url(path):
    return 'gradio_api/file=' + urllib.parse.quote(path.replace('\\', '/'))


def cards_html(cards):
    """Candidates or takes as cards, each with its own player."""
    if not cards:
        return ''
    out = ['<div class="cards">']
    for c in cards:
        audio = '<audio controls preload="none" src="%s"></audio>' % file_url(c['file']) if c.get('file') else ''
        out.append('<div class="card%s"><div class="card-head"><b>%s</b> <span>%s</span></div>%s'
                   '<div class="card-note">%s</div></div>' % (' ok' if c['ok'] else '', html.escape(c['title']),
                                                              html.escape(c['sub']), audio, html.escape(c['note'])))
    out.append('</div>')
    return ''.join(out)


CSS = """
.studio-head h1 {margin-bottom: 0}
.studio-status {color: var(--body-text-color-subdued); font-size: 14px}
.cards {display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px}
.card {border: 1px solid var(--border-color-primary); border-radius: 10px; padding: 10px 12px;
       background: var(--block-background-fill)}
.card.ok {border-color: var(--color-accent)}
.card audio {width: 100%; height: 36px; margin: 8px 0 4px}
.card-head span, .card-note {color: var(--body-text-color-subdued); font-size: 14px}
.run-box {border: 1px solid var(--border-color-primary); border-radius: 10px; padding: 14px 16px}
.run-bar {height: 10px; border-radius: 5px; background: var(--neutral-200); overflow: hidden; margin: 10px 0 6px}
.run-bar > div {height: 100%; background: var(--color-accent)}
.run-sub {color: var(--body-text-color-subdued); font-size: 14px}
.studio-table {--font-mono: var(--font)}
.studio-table td, .studio-table th, .studio-table td *, .studio-table th * {font-family: var(--font) !important}
.studio-table td {cursor: pointer}
"""

HELP = """
### How a voice is made

1. **Design.** A voice starts as a description and a sample line. The voice designer (Qwen3-TTS VoiceDesign)
   reads the sample line in a voice that fits the description. Every take comes out different, so the studio
   makes several candidates at once. The cast that comes with Voice Studio has a finished audition for every
   character: you only design a voice to change one.
2. **Check.** Each candidate is checked for gender in two ways: CLAP, a model that compares the sound with
   "a man speaking" and "a woman speaking", and its pitch. The designer often turns a man's description into
   a woman (about 60 of the cast came out wrong before these checks). Candidates that pass both are marked ✓.
3. **Use.** The candidate you pick becomes the character's voice (`work/voices/<id>_<key>.wav`).
   `cast.json` and `job.json` get its description, and every line of the character is renamed for the new
   voice, so all of them count as not made yet. The old files stay; a backup of both files goes to
   `work/studio/backups`.
4. **Generate.** The generator clones the voice for each line (Qwen3-TTS Base). Whisper transcribes every
   take and the line is made again, up to 3 times, while Whisper hears something else. Lines are saved as
   `work/parts/<id>.wav`.
5. **Into the game.** The generator keeps the voice pack folder up to date while it runs (every two minutes),
   and **Build the pack** on the Generate tab does it at once. A running game picks up new clips by itself.

### Tips

- Booming or shouting men speak high: for them raise the pitch limit to 260 Hz and the check to 90%.
- A woman who still sounds low: raise the limit to 190 Hz and leave out words like husky, smoky, gravelly, deep.
- One-word lines ("Ale!", "Mmmm...", "NO!") often come out silent. On Lines, give the line a longer sentence
  to be said in ("Ale! Bring me another, barkeep!"); the line is cut out of it.
- The generator needs the GPU to itself. The studio frees its own models when a run starts, and waits with
  its GPU work until the run is over. A bigger batch is faster, until the card is full: then it slows down.
- The Avatar ("0") is cloned from takes picked by hand, not designed.
"""


def build():
    D.refresh()
    with gr.Blocks(title='Britannia Relit Voice Studio', delete_cache=(86400, 86400)) as demo:
        with gr.Row(elem_classes='studio-head'):
            gr.Markdown('# Britannia Relit Voice Studio')
        status = gr.Markdown(elem_classes='studio-status')
        line_i = gr.State(-1)
        takes = gr.State([])
        with gr.Tabs(selected='cast') as tabs:
            with gr.Tab('Cast', id='cast') as cast_tab:
                gr.Markdown('Every character with a voice. Click one to open it. **Check every voice** listens '
                            'to each voice and measures its gender (about a minute).')
                with gr.Row(equal_height=True):
                    query = gr.Textbox(placeholder='Find a character', show_label=False, scale=3)
                    only = gr.Checkbox(label='Only the ones to look at', scale=1)
                    check_all = gr.Button('Check every voice', scale=1)
                table = gr.Dataframe(value=cast_rows(), headers=CAST_HEADERS, interactive=False, wrap=True,
                                     elem_classes='studio-table',
                                     max_height=680,
                                     column_widths=['20%', '7%', '9%', '20%', '9%', '12%', '23%'])

            with gr.Tab('Character', id='character'):
                with gr.Row(equal_height=True):
                    pick = gr.Dropdown(choices=D.choices(), value=None, label='Character', scale=1)
                    summary = gr.Markdown('Pick a character.')
                with gr.Tabs():
                    with gr.Tab('Voice'):
                        with gr.Row():
                            with gr.Column(scale=3):
                                cur_desc = gr.Textbox(label='Description', interactive=False, lines=4)
                                cur_sample = gr.Textbox(label='Sample line it was designed with',
                                                        interactive=False, lines=2)
                            with gr.Column(scale=2):
                                cur_audio = gr.Audio(label='Voice', type='filepath', interactive=False)
                                cur_check = gr.Markdown()
                                recheck = gr.Button('Check its gender')

                    with gr.Tab('New voice'):
                        with gr.Row():
                            with gr.Column(scale=3):
                                want = gr.Radio(['Man', 'Woman'], value='Man', label='Cast as')
                                new_desc = gr.Textbox(label='Description', lines=4,
                                                      info='Age, voice, manner, accent. Husky, smoky or gravelly '
                                                           'pull a woman toward a man.')
                                new_sample = gr.Textbox(label='Sample line', lines=2,
                                                        info='A line in character, 15 to 30 words. Every line is '
                                                             'cloned from how this one sounds.')
                                lead = gr.Checkbox(value=True,
                                                   label='Begin the description with "clearly a man\'s voice" '
                                                         '(or a woman\'s)')
                            with gr.Column(scale=2):
                                n_cand = gr.Slider(2, SLOTS, value=8, step=1, label='Candidates')
                                sure = gr.Slider(50, 99, value=SURE, step=1, label='How sure the gender check must be (%)')
                                limit = gr.Slider(100, 320, value=LIMIT['M'], step=5, label='Pitch limit (Hz)',
                                                  info='A man must be below it, a woman above it.')
                                seed = gr.Number(value=0, precision=0, label='Seed (0: a new one each time)')
                                design_btn = gr.Button('Design candidates', variant='primary')
                        cand_note = gr.Markdown()
                        # Cards as HTML: here a Column shown from an event did not come back.
                        cand_html = gr.HTML()
                        with gr.Row():
                            cand_pick = gr.Radio([], label='Candidate', scale=4)
                            use_btn = gr.Button('Use this voice', variant='primary', scale=1)

                    with gr.Tab('Lines'):
                        with gr.Row():
                            show = gr.Radio(['All', 'Not made yet', 'Whisper unsure'], value='All',
                                            show_label=False, scale=3)
                            gen_char = gr.Button('Generate the lines not made yet', scale=1)
                        lines_tbl = gr.Dataframe(headers=LINE_HEADERS, interactive=False, wrap=True, max_height=380,
                                                 elem_classes='studio-table',
                                                 column_widths=['6%', '58%', '8%', '28%'])
                        with gr.Row():
                            with gr.Column(scale=3):
                                line_md = gr.Markdown('Click a line to hear it and make new takes.')
                            with gr.Column(scale=2):
                                line_audio = gr.Audio(label='In the game now', type='filepath', interactive=False)
                        with gr.Row():
                            n_takes = gr.Slider(1, TAKE_SLOTS, value=3, step=1, label='Takes', scale=1)
                            carrier = gr.Textbox(label='Say it inside (optional)', scale=3,
                                                 info='For one-word lines the model leaves silent: a longer sentence '
                                                      'that contains the line, e.g. "Ale! Bring me another, '
                                                      'barkeep!". The line is cut out of it.')
                            takes_btn = gr.Button('Make new takes', variant='primary', scale=1)
                        take_note = gr.Markdown()
                        take_html = gr.HTML()
                        with gr.Row():
                            take_pick = gr.Radio([], label='Take', scale=4)
                            use_take_btn = gr.Button('Use this take', variant='primary', scale=1)

                    with gr.Tab('Try a line'):
                        try_text = gr.Textbox(label='Text', lines=3,
                                              placeholder='Anything: a line you are thinking of adding, a name '
                                                          'to check how it is said…')
                        try_btn = gr.Button('Say it in this voice', variant='primary')
                        try_audio = gr.Audio(type='filepath', interactive=False, show_label=False)
                        try_md = gr.Markdown()

            with gr.Tab('Generate', id='generate') as gen_tab:
                run_html = gr.HTML()
                with gr.Row(equal_height=True):
                    scope = gr.Radio(['Every line not made yet', 'Only these characters'],
                                     value='Every line not made yet', label='Make', scale=2)
                    chosen = gr.Dropdown(choices=D.choices(), multiselect=True, label='Characters', scale=3)
                    batch = gr.Slider(1, 12, value=device.default_batch(), step=1, label='Batch size', scale=2,
                                      info='Lines at once. The default is what fits this GPU now.')
                with gr.Row():
                    start = gr.Button('Start', variant='primary')
                    stop = gr.Button('Stop', variant='stop')
                with gr.Row(equal_height=True):
                    pack_box = gr.Textbox(value=pack_dir(), label='Voice pack folder', scale=4,
                                          info='Where the game finds the voices. The generator keeps it up to date.')
                    pack_btn = gr.Button('Build the pack', scale=1)
                pack_md = gr.Markdown()
                missing_md = gr.Markdown()
                missing_tbl = gr.Dataframe(headers=['Character', 'Id', 'Lines not made'], interactive=False,
                                           elem_classes='studio-table',
                                           max_height=260, show_label=False)
                log = gr.Textbox(label='Log', lines=12, max_lines=12, autoscroll=True, interactive=False)

            with gr.Tab('How it works'):
                gr.Markdown(HELP)

        cand_outs = [cand_note, cand_html, cand_pick]
        take_outs = [take_html, take_pick]

        # ---- candidates and takes -------------------------------------------------

        def cand_view(v, want_label, sure_v, limit_v):
            meta = read_json(latest_path(v), None) if v else None
            items = meta['items'] if meta else []
            w = {'Man': 'M', 'Woman': 'F'}[want_label]
            ok = [passes(w, it['man'], it['hz'], sure_v, limit_v) for it in items]
            margin = [(it['man'] if w == 'M' else 1 - it['man']) if o else -1 for it, o in zip(items, ok)]
            best = int(np.argmax(margin)) if any(ok) else -1
            out, cards = {}, []
            for k, it in enumerate(items):
                verdict = ('✓ passes' + (', the best' if k == best else '')) if ok[k] else \
                    '✗ sounds like %s' % ('a woman' if it['man'] < 0.5 else 'a man') \
                    if (it['man'] < 0.5) != (w == 'F') else '✗ outside the limits'
                cards.append({'title': '#%d' % (k + 1), 'sub': '%s, %d Hz' % (sounds_like(it['man']), it['hz']),
                              'file': it['file'], 'note': verdict, 'ok': ok[k]})
            out[cand_html] = cards_html(cards)
            labels = ['#%d' % (k + 1) for k in range(len(items))]
            out[cand_pick] = gr.Radio(choices=labels, value=labels[best] if best >= 0 else None)
            if meta:
                out[cand_note] = ('**%d of %d pass.** Designed %s with seed %d from:  \n*%s*' % (
                    sum(ok), len(items), meta['when'], meta['seed'], meta['instruct']))
            else:
                out[cand_note] = 'No candidates yet. Edit the description, then **Design candidates**.'
            return out

        def takes_view(ts):
            cards = [{'title': 'Take %d' % (k + 1), 'sub': '' if t.get('missing') else '%.1f s' % t['seconds'],
                      'file': t.get('file'), 'note': take_note_text(t), 'ok': not t.get('missing') and t['wer'] <= 0.15}
                     for k, t in enumerate(ts)]
            made = [(k, t) for k, t in enumerate(ts) if not t.get('missing')]
            labels = ['Take %d' % (k + 1) for k, _ in made]
            good = ['Take %d' % (k + 1) for k, t in made if t['wer'] <= 0.15]
            return {take_html: cards_html(cards),
                    take_pick: gr.Radio(choices=labels, value=(good or labels or [None])[0])}

        def line_view(v, i):
            if i < 0 or not v:
                return {line_md: 'Click a line to hear it and make new takes.', line_audio: None}
            clip, p = D.lines[v][i]
            made = p['id'] in D.parts
            r = D.report.get(p['id'] + '.wav') if made else None
            text = '**Line %d** · clip `%s`  \n“%s”' % (i + 1, clip, p['text'])
            if not made:
                text += '  \n*Not made yet.*'
            elif unsure(r):
                text += '  \nWhisper heard: “%s”' % r['heard'] if r.get('heard') is not None else \
                    '  \nWhisper could not check it.'

            return {line_md: text, line_audio: os.path.join(PARTS, p['id'] + '.wav') if made else None}

        char_outs = [summary, cur_desc, cur_sample, cur_audio, cur_check, want, new_desc, new_sample, limit,
                     lines_tbl, show, line_md, line_audio, try_audio, try_md, line_i, takes, take_note,
                     *cand_outs, *take_outs]

        def open_character(v, sure_v):
            D.refresh()
            if not v or v not in D.lines:
                return {summary: 'Pick a character.'}
            spec, w = D.spec(v), D.want(v)
            wl = 'Woman' if w == 'F' else 'Man'
            lim = LIMIT['F' if w == 'F' else 'M']
            out = {summary: summary_md(v), cur_desc: spec['instruct'], cur_sample: spec['ref_text'],
                   cur_audio: D.voice_file(v) if os.path.exists(D.voice_file(v)) else None,
                   cur_check: check_md(w, D.check(v), D.child(v)), want: wl, new_desc: strip_lead(spec['instruct']),
                   new_sample: spec['ref_text'], limit: lim, lines_tbl: line_rows(v), show: 'All',
                   try_audio: None, try_md: '', line_i: -1, takes: [], take_note: ''}
            out.update(line_view(v, -1))
            out.update(cand_view(v, wl, sure_v, lim))
            out.update(takes_view([]))
            return out

        # ---- handlers -------------------------------------------------------------

        def tick():
            st = run_state()
            pct = 100 * st['done'] / st['total'] if st['total'] else (100 if st['exit'] == 0 else 0)
            head = run_summary(st)
            if st['running'] or st['total'] is not None:
                sub = 'The voice pack is updated every two minutes while it runs; the log is work/generate.log.' \
                    if st['running'] else 'Build the pack (below) to put the newest lines in the game.'
                box = ('<div class="run-box"><b>%s</b><div class="run-bar"><div style="width:%.1f%%"></div>'
                       '</div><div class="run-sub">%s</div></div>' % (head, pct, sub))
            else:
                box = '<div class="run-box"><b>%s</b></div>' % head
            models = ' · studio models loaded' if G.m else ''
            return {status: '%s · %s%s' % (gpu_reading(), head, models), run_html: box, log: st['log']}

        def missing_rows():
            D.refresh()
            rows = [[D.name(v), v, n] for v in D.voices() if (n := D.missing(v))]
            total = len({p['id'] for v in D.lines for _, p in D.lines[v]})
            text = ('**Every line is made** (%d).' % total if not rows else
                    '**%d of %d lines not made yet**, for %d characters:' % (sum(r[2] for r in rows), total, len(rows)))
            return text, rows

        def do_check_all(q, o, progress=gr.Progress()):
            gpu_free()
            with G.lock:
                D.refresh()
                checks = read_json(CHECKS, {})
                todo = [v for v in D.voices() if not D.check(v) and os.path.exists(D.voice_file(v))]
                for i, v in enumerate(progress.tqdm(todo, desc='Listening to each voice')):
                    check_voice(v, checks)
                    if i % 20 == 19:
                        write_json(CHECKS, checks)
                write_json(CHECKS, checks)
            return cast_rows(q, o)

        def do_recheck(v):
            if not v:
                raise gr.Error('Pick a character first.')
            gpu_free()
            with G.lock:
                checks = read_json(CHECKS, {})
                check_voice(v, checks)
                write_json(CHECKS, checks)
            D.refresh()
            return check_md(D.want(v), D.check(v), D.child(v))

        def from_table(evt: gr.SelectData):
            v = str(evt.row_value[1])
            return gr.Dropdown(value=v), gr.Tabs(selected='character')

        def do_design(v, want_label, desc, sample, use_lead, n, seed_v, sure_v, limit_v, progress=gr.Progress()):
            if not v:
                raise gr.Error('Pick a character first.')
            desc, sample = strip_lead(' '.join(desc.split())), ' '.join(sample.split())
            if len(desc.split()) < 4 or len(sample.split()) < 5:
                raise gr.Error('Write a description and a sample line of a few words at least.')
            gpu_free()
            w = {'Man': 'M', 'Woman': 'F'}[want_label]
            instruct = LEAD[w] + desc if use_lead else desc
            seed_v = int(seed_v) or random.randint(1, 99999)
            d = os.path.join(STUDIO, 'candidates', v)
            os.makedirs(d, exist_ok=True)
            stamp = time.strftime('%Y%m%d-%H%M%S')
            n = int(n)
            with G.lock:
                progress(0.05, desc='Loading the voice designer')
                m = G.get('design')
                progress(0.25, desc='Designing %d voices' % n)
                torch.manual_seed(seed_v)
                wavs, sr = m.generate_voice_design(text=[sample] * n, language=['English'] * n,
                                                   instruct=[instruct] * n,
                                                   max_new_tokens=int(13 * (3.0 + 0.6 * len(sample.split()))))
                device.empty_cache()    # room for the check
                progress(0.85, desc='Checking each one')
                items = []
                for k, wav in enumerate(wavs):
                    f = os.path.join(d, '%s_%d.wav' % (stamp, k))
                    sf.write(f, wav, sr)
                    man, hz = measure(wav, sr)
                    items.append({'file': f, 'man': man, 'hz': hz})
                del wavs
                device.empty_cache()
            write_json(latest_path(v), {'instruct': instruct, 'ref_text': sample, 'want': w, 'seed': seed_v,
                                        'when': time.strftime('%d %b %H:%M'), 'items': items})
            return cand_view(v, want_label, sure_v, limit_v)

        def use_candidate(v, choice, sure_v):
            if gen_procs():
                raise gr.Error('Stop the generator first: it is working from the current voices.')
            if not v or not choice:
                raise gr.Error('Pick a candidate first.')
            k = int(choice.lstrip('#')) - 1
            meta = read_json(latest_path(v), None)
            if not meta or k >= len(meta['items']):
                raise gr.Error('That candidate is gone. Design new ones.')
            it = meta['items'][k]
            set_voice(v, meta['instruct'], meta['ref_text'], it['file'], it['man'], it['hz'], meta['want'])
            gr.Info('%s now has candidate #%d. Their %d lines are not made yet in this voice: generate them on '
                    'the Lines or Generate tab.' % (D.name(v), k + 1, D.missing(v)))
            return open_character(v, sure_v)

        def pick_line(v, show_v, evt: gr.SelectData):
            i = int(evt.row_value[0]) - 1
            out = line_view(v, i)
            out[line_i] = i
            out[takes] = []
            out[take_note] = ''
            out.update(takes_view([]))
            return out

        def do_takes(v, i, n, carrier_v, progress=gr.Progress()):
            if not v or i < 0:
                raise gr.Error('Click a line first.')
            gpu_free()
            clip, p = D.lines[v][i]
            say = ' '.join((carrier_v or '').split()) or p['text']
            if say != p['text'] and not set(words(p['text'])) <= set(words(say)):
                raise gr.Error('The longer sentence has to contain the line.')
            n = int(n)
            d = os.path.join(STUDIO, 'takes')
            os.makedirs(d, exist_ok=True)
            stamp = time.strftime('%Y%m%d-%H%M%S')
            ts = []
            with G.lock:
                progress(0.05, desc='Loading the voice')
                m = G.get('base')
                prompt = G.prompt(v, D.voice_file(v), D.spec(v)['ref_text'])
                progress(0.3, desc='Saying it %d times' % n)
                wavs, sr = m.generate_voice_clone(text=[say] * n, language=['English'] * n,
                                                  voice_clone_prompt=[prompt] * n,
                                                  max_new_tokens=int(13 * (3.0 + 0.6 * len(say.split()))))
                device.empty_cache()    # room for Whisper
                progress(0.8, desc='Listening to each take')
                for k, wav in enumerate(wavs):
                    wav = np.asarray(wav, dtype=np.float32)
                    if say != p['text']:
                        wav = cut_line(wav, sr, p['text'], say)
                        if wav is None:
                            ts.append({'missing': True})
                            continue
                    heard = hear(wav, sr)['text'].strip()
                    f = os.path.join(d, '%s_%s_%d.wav' % (p['id'], stamp, k))
                    sf.write(f, wav, sr)
                    ts.append({'file': f, 'heard': heard, 'wer': round(wer(p['text'], heard), 3),
                               'seconds': round(len(wav) / sr, 2)})
                del wavs
                device.empty_cache()
            out = takes_view(ts)
            out[takes] = ts
            good = sum(1 for x in ts if not x.get('missing') and x['wer'] <= 0.15)
            out[take_note] = '%d new takes of line %d, %d of them heard right by Whisper. **Use this take** puts one ' \
                             'in the game.' % (len(ts), i + 1, good)
            return out

        def use_take(v, i, ts, choice, show_v):
            if gen_procs():
                raise gr.Error('Wait until the generator is done: it writes the same files.')
            k = int(choice.split()[-1]) - 1 if choice else -1
            if not v or i < 0 or not 0 <= k < len(ts) or ts[k].get('missing'):
                raise gr.Error('Pick a take first.')
            clip, p = D.lines[v][i]
            keep_part(p['id'], ts[k])
            D.refresh()
            gr.Info('Take %d is the line now. Build the pack to hear it in the game.' % (k + 1))
            out = line_view(v, i)
            out[line_audio] = ts[k]['file']    # the same name as before; show the new sound
            out[lines_tbl] = line_rows(v, show_v)
            out[summary] = summary_md(v)
            return out

        def do_try(v, text, progress=gr.Progress()):
            text = ' '.join((text or '').split())
            if not v or not text:
                raise gr.Error('Pick a character and write something to say.')
            gpu_free()
            d = os.path.join(STUDIO, 'takes')
            os.makedirs(d, exist_ok=True)
            with G.lock:
                progress(0.1, desc='Loading the voice')
                m = G.get('base')
                prompt = G.prompt(v, D.voice_file(v), D.spec(v)['ref_text'])
                progress(0.4, desc='Saying it')
                wavs, sr = m.generate_voice_clone(text=[text], language=['English'], voice_clone_prompt=[prompt],
                                                  max_new_tokens=int(13 * (3.0 + 0.6 * len(text.split()))))
                wav = np.asarray(wavs[0], dtype=np.float32)
                device.empty_cache()
                heard = hear(wav, sr)['text'].strip()
            f = os.path.join(d, 'try_%s_%s.wav' % (v, time.strftime('%Y%m%d-%H%M%S')))
            sf.write(f, wav, sr)
            e = wer(text, heard)
            return f, ('Whisper heard it right.' if e <= 0.15 else 'Whisper heard: “%s”' % heard)

        def do_start(scope_v, chosen_v, batch_v):
            start_run(chosen_v if scope_v == 'Only these characters' else None, batch_v)
            return missing_rows()

        def do_start_char(v):
            if not v:
                raise gr.Error('Pick a character first.')
            start_run([v], 0)
            return (gr.Tabs(selected='generate'),) + missing_rows()

        def do_stop():
            stop_run()
            return missing_rows()

        # ---- wiring ---------------------------------------------------------------

        gpu = dict(concurrency_id='gpu', concurrency_limit=1)
        demo.load(tick, outputs=[status, run_html, log])
        gr.Timer(3).tick(tick, outputs=[status, run_html, log], show_progress='hidden')
        in_order = dict(show_progress='hidden', concurrency_id='cast_table', concurrency_limit=1)
        cast_tab.select(cast_rows, [query, only], table, **in_order)
        query.change(cast_rows, [query, only], table, **in_order)
        only.change(cast_rows, [query, only], table, **in_order)
        check_all.click(oom_guard(do_check_all), [query, only], table, **gpu)
        table.select(from_table, None, [pick, tabs])
        pick.change(open_character, [pick, sure], char_outs)
        recheck.click(oom_guard(do_recheck), pick, cur_check, **gpu)
        want.input(lambda wl: LIMIT['F' if wl == 'Woman' else 'M'], want, limit).then(
            cand_view, [pick, want, sure, limit], cand_outs)
        for c in (sure, limit):
            c.release(cand_view, [pick, want, sure, limit], cand_outs, show_progress='hidden')
        design_btn.click(oom_guard(do_design), [pick, want, new_desc, new_sample, lead, n_cand, seed, sure, limit],
                         cand_outs, show_progress_on=cand_note, **gpu)
        use_btn.click(use_candidate, [pick, cand_pick, sure], char_outs)
        show.change(line_rows, [pick, show], lines_tbl, show_progress='hidden')
        lines_tbl.select(pick_line, [pick, show], [line_md, line_audio, line_i, takes, take_note, *take_outs])
        takes_btn.click(oom_guard(do_takes), [pick, line_i, n_takes, carrier], [take_note, takes, *take_outs],
                        show_progress_on=take_note, **gpu)
        use_take_btn.click(use_take, [pick, line_i, takes, take_pick, show], [line_md, line_audio, lines_tbl, summary])
        try_btn.click(oom_guard(do_try), [pick, try_text], [try_audio, try_md], **gpu)
        gen_char.click(do_start_char, pick, [tabs, missing_md, missing_tbl])
        gen_tab.select(missing_rows, None, [missing_md, missing_tbl], show_progress='hidden')
        start.click(do_start, [scope, chosen, batch], [missing_md, missing_tbl])
        stop.click(do_stop, None, [missing_md, missing_tbl])
        pack_btn.click(build_pack, pack_box, pack_md)
    return demo


def oom_guard(fn):
    """Out of GPU memory: give back all of it and say what to do, instead of a
    stack trace. The next try loads only what it needs."""
    import functools

    @functools.wraps(fn)
    def run(*a, **k):
        try:
            return fn(*a, **k)
        except torch.OutOfMemoryError:
            with G.lock:
                G.unload()
            raise gr.Error('The GPU ran out of memory. Close other programs that use it (a game, a 3D or video '
                           'app, browser tabs with video) and try again.')
    return run


def port_busy(port):
    with socket.socket() as s:
        return s.connect_ex(('127.0.0.1', port)) == 0


def clean_takes():
    d = os.path.join(STUDIO, 'takes')
    if os.path.isdir(d):
        for f in os.listdir(d):    # takes are only for listening; the kept ones were copied
            p = os.path.join(d, f)
            if time.time() - os.path.getmtime(p) > 3 * 86400:
                os.remove(p)


def main(work, port=7860, open_browser=True, listen=False):
    url = 'http://127.0.0.1:%d' % port
    if port_busy(port):
        print('Voice Studio already runs at', url, flush=True)
        if open_browser:
            webbrowser.open(url)
        return
    init(work)
    if not os.path.exists(JOB):
        raise SystemExit('Read the game first:  voices extract --game "<your ULTIMA7 folder>"')
    clean_takes()
    theme = gr.themes.Soft(primary_hue='amber', secondary_hue='slate', neutral_hue='slate',
                           font=['Segoe UI', 'system-ui', 'sans-serif'])
    print(time.strftime('%Y-%m-%d %H:%M'), 'Voice Studio at', url, '(Ctrl+C stops it)', flush=True)
    build().queue(default_concurrency_limit=4).launch(
        server_name='0.0.0.0' if listen else '127.0.0.1', server_port=port, inbrowser=open_browser,
        theme=theme, css=CSS, allowed_paths=[ROOT], show_error=True, footer_links=['gradio'])
