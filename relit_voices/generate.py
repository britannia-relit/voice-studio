"""Generate voice clips with Qwen3-TTS.

    python -m relit_voices.generate job.json workdir [--only-voices]

job.json (from workspace.build):
  {"voices": {"<voice>": {"instruct": "...", "ref_text": "...", "key": "..."}},
   "clips":  [{"file": "...", "parts": [{"voice": "<voice>", "text": "...", "id": "..."}]}]}

1. Each voice is designed from its description (VoiceDesign model): it
   speaks ref_text, saved as voices/<voice>_<key>.wav (key: hash of the
   description).  An existing file is kept, so a voice can be re-rolled by
   deleting it, or replaced by a real sample.
2. Every part is spoken in its voice by cloning that sample (Base model):
   parts/<id>.wav.  Existing parts are skipped.
3. Each part is transcribed (Whisper) and re-generated, up to --tries
   times, while the transcript is too far from the text; the best take is
   kept.  report.json lists every part with its word error rate.
"""
import argparse, json, os, re, sys, time

import numpy as np
import soundfile as sf
import torch

from . import device

DESIGN = 'Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign'
BASE = 'Qwen/Qwen3-TTS-12Hz-1.7B-Base'


def load(model_id):
    from qwen_tts import Qwen3TTSModel
    return Qwen3TTSModel.from_pretrained(model_id, device_map=device.device(), dtype=device.dtype(),
                                         attn_implementation='sdpa')


def asr_kwargs():
    """English-only Whisper models take no language or task."""
    return {} if device.asr_model().endswith('.en') else {'generate_kwargs': {'language': 'en', 'task': 'transcribe'}}


def load_asr():
    from transformers import pipeline
    return pipeline('automatic-speech-recognition', model=device.asr_model(), dtype=device.asr_dtype(), device=device.asr_device(),
                    model_kwargs={'attn_implementation': 'sdpa'})


def words(s):
    return re.findall(r"[a-z0-9']+", s.lower().replace('’', "'"))


def wer(ref, hyp):
    r, h = words(ref), words(hyp)
    if not r:
        return 0.0
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / len(r)


def args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('job')
    ap.add_argument('out')
    ap.add_argument('--only-voices', action='store_true')
    ap.add_argument('--tries', type=int, default=3)
    ap.add_argument('--max-wer', type=float, default=0.15)
    ap.add_argument('--batch', type=int, default=0, help='lines at once (0: what fits the GPU)')
    ap.add_argument('--kinds', default='speech', help='which parts to make (speech, narr)')
    ap.add_argument('--voices', default='', help='only these voice ids (comma-separated)')
    return ap.parse_args(argv)


def main(argv=None):
    run(args(argv))


def run(a):
    a.batch = a.batch or device.default_batch()
    device.asr_model(), device.asr_device()    # chosen now, while the memory is still free
    print('on', device.describe().replace('batch %d' % device.default_batch(), 'batch %d' % a.batch), flush=True)
    job = json.load(open(a.job, encoding='utf-8'))
    vdir, pdir = os.path.join(a.out, 'voices'), os.path.join(a.out, 'parts')
    os.makedirs(vdir, exist_ok=True)
    os.makedirs(pdir, exist_ok=True)

    kinds = set(a.kinds.split(','))
    if a.voices:
        only = set(a.voices.split(','))
        for c in job['clips']:
            c['parts'] = [p for p in c['parts'] if p['voice'] in only]
    needed = {p['voice'] for c in job['clips'] for p in c['parts'] if p.get('kind', 'speech') in kinds}
    job['voices'] = {v: spec for v, spec in job['voices'].items() if v in needed}
    vfile = {v: os.path.join(vdir, '%s_%s.wav' % (v, spec['key'])) for v, spec in job['voices'].items()}
    todo = [v for v in job['voices'] if not os.path.exists(vfile[v])]
    if todo:
        m = load(DESIGN)
        for v in todo:
            spec = job['voices'][v]
            wavs, sr = m.generate_voice_design(text=spec['ref_text'], language='English',
                                               instruct=spec['instruct'])
            sf.write(vfile[v], wavs[0], sr)
            print('voice', v, '%.1fs' % (len(wavs[0]) / sr), flush=True)
        del m
        device.empty_cache()
    if a.only_voices:
        return

    m = load(BASE)
    prompts = {}
    for v, spec in job['voices'].items():
        prompts[v] = m.create_voice_clone_prompt(ref_audio=vfile[v],
                                                 ref_text=spec['ref_text'], x_vector_only_mode=False)[0]
    asr = load_asr()

    items, queued = [], set()
    for c in job['clips']:
        for p in c['parts']:
            path = os.path.join(pdir, p['id'] + '.wav')
            if not os.path.exists(path) and p.get('kind', 'speech') in kinds and path not in queued:
                queued.add(path)
                items.append((path, p['voice'], p['text']))
    print(len(items), 'parts to generate', flush=True)
    report_path = os.path.join(a.out, 'report.json')
    report = json.load(open(report_path)) if os.path.exists(report_path) else {}
    t0 = time.time()
    # In job order (the job puts what to hear first first); retry the
    # takes Whisper can't follow.
    # A batch takes as long as its longest line, so lines of a similar length
    # go together: sorted by length within windows of 200 (which keeps the
    # job's order roughly, town by town).
    items = [it for w in range(0, len(items), 200)
             for it in sorted(items[w:w + 200], key=lambda it: len(it[2].split()))]
    # Batches by size: up to --batch long lines, more short ones (barks), so
    # the memory a batch needs stays about the same.
    batches, cur, words = [], [], 0
    for it in items:
        n = len(it[2].split())
        if cur and (len(cur) >= 2 * a.batch or words + n > a.batch * 14):
            batches.append(cur)
            cur, words = [], 0
        cur.append(it)
        words += n
    if cur:
        batches.append(cur)
    done = 0
    for batch in batches:
        best = {}
        pending = batch
        for attempt in range(a.tries):
            if not pending:
                break
            # A cap on length (the codec makes ~12.5 frames a second): now and then
            # the model doesn't stop after a short line, and the whole batch waits.
            longest = max(len(t.split()) for _, _, t in pending)
            cap = int(13 * (3.0 + 0.6 * longest))
            wavs, sr = m.generate_voice_clone(text=[t for _, _, t in pending], language=['English'] * len(pending),
                                              voice_clone_prompt=[prompts[v] for _, v, _ in pending],
                                              max_new_tokens=cap)
            retry = []
            heard = transcribe(asr, wavs, sr)
            for (path, v, text), w, h in zip(pending, wavs, heard):
                hyp = h['text']
                if hyp is None:    # not checked: keep it, unless a checked take comes along
                    if path not in best:
                        best[path] = (None, w, None, attempt + 1)
                    continue
                e = wer(text, hyp)
                if path not in best or best[path][0] is None or e < best[path][0]:
                    best[path] = (e, w, hyp, attempt + 1)
                if e > a.max_wer:
                    retry.append((path, v, text))
            pending = retry
        for path, (e, w, hyp, tries) in best.items():
            sf.write(path, w, sr)
            report[os.path.basename(path)] = {'wer': None if e is None else round(e, 3), 'tries': tries,
                                              'heard': None if hyp is None else hyp.strip(),
                                              'seconds': round(len(w) / sr, 2)}
        json.dump(report, open(report_path, 'w'), indent=0)
        # Give back what this batch held: on Windows, a GPU that runs out spills
        # into system memory and everything slows to a crawl instead of failing.
        del wavs
        device.empty_cache()
        done += len(batch)
        print('%d/%d  %.0fs' % (done, len(items), time.time() - t0), flush=True)
        if getattr(a, 'on_batch', None):
            a.on_batch()


def transcribe(asr, wavs, sr):
    """Whisper's transcript of each take (None if it fails: the take is kept,
    marked unchecked).  Takes over 30 s need chunking, which can't share a
    batch; when a batch doesn't fit in memory, one at a time."""
    audio = [resample(w, sr) for w in wavs]
    out = [None] * len(audio)
    kw = asr_kwargs()
    short = [i for i, a in enumerate(audio) if len(a) < 29 * 16000]
    if len(short) > 1:
        try:
            res = asr([{'raw': audio[i], 'sampling_rate': 16000} for i in short], batch_size=len(short), **kw)
            for i, r in zip(short, res):
                out[i] = r['text']
        except torch.OutOfMemoryError:
            device.empty_cache()
    for i in range(len(audio)):
        if out[i] is None:
            try:
                extra = {} if i in short else {'chunk_length_s': 30}
                out[i] = asr({'raw': audio[i], 'sampling_rate': 16000}, **extra, **kw)['text']
            except Exception as e:
                device.empty_cache()
                print('Whisper could not check a line:', str(e).split('\n')[0][:200], flush=True)
    return [{'text': t} for t in out]


def resample(w, sr):
    w = np.asarray(w, dtype=np.float32)
    n = int(len(w) * 16000 / sr)
    return np.interp(np.linspace(0, len(w) - 1, n), np.arange(len(w)), w).astype(np.float32)


if __name__ == '__main__':
    main()
