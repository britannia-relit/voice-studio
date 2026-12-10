"""Britannia Relit Voice Studio: voice Ultima VII: The Black Gate from your own copy.

    voices check                         what this computer can do
    voices extract --game "<ULTIMA7>"    read every line from the game
    voices generate [--to "<pack>"]      speak them (resumes where it stopped)
    voices pack --to "<pack>"            build the voice pack the game plays
    voices studio                        the browser app: cast, voices, single lines
    voices all --game "<ULTIMA7>" --to "<pack>"    all of it in one go

Everything is kept in work/ (or --work DIR): stop at any time, and a new run
makes only what is missing.
"""
import argparse, os, sys, time

from .workspace import Work, build, extract, read_json, status


def pack_to(work, to, narrated):
    from .pack import build as pack_build
    made, missing = pack_build(work.job, work.parts, to, work.overrides, narrated)
    return made, missing


def cmd_check(a, work):
    import torch
    from . import device
    print('Python', sys.version.split()[0], '· PyTorch', torch.__version__)
    print('Runs on:', device.describe())
    if device.kind() == 'cpu':
        print('  No GPU found. It works, but a line takes about a minute: weeks for the whole game.')
    elif device.memory_gb() < 7.5:
        print('  Less than 8 GB for the models: it may not fit. Close other programs that use the GPU.')
    st = status(work)
    if st:
        print('Work folder: %s\n  %d of %d lines made%s' % (
            work.root, st['speech_done'], st['speech'],
            ' (and %d of %d narration parts)' % (st['narr_done'], st['narr']) if st['narr_done'] else ''))
    else:
        print('Work folder: %s (no game read yet)' % work.root)


def cmd_extract(a, work):
    extract(work, a.game)


def cmd_build(a, work):
    build(work.make())


def gen_args(a, work):
    from . import generate
    g = generate.args([work.job, work.root, '--batch', str(a.batch or 0), '--tries', str(a.tries),
                       '--kinds', 'speech,narr' if a.narration else 'speech', '--voices', a.voices or ''])
    if a.to:
        last = [time.time()]

        def on_batch():    # new lines reach a running game every few minutes
            if time.time() - last[0] > 120:
                made, _ = pack_to(work, a.to, a.narration)
                if made:
                    print('pack: %d new clips' % made, flush=True)
                last[0] = time.time()
        g.on_batch = on_batch
    return g


def cmd_generate(a, work):
    if not os.path.exists(work.job):
        raise SystemExit('Read the game first:  voices extract --game "<your ULTIMA7 folder>"')
    from . import generate
    try:
        generate.run(gen_args(a, work))
        if a.to:
            cmd_pack(a, work)
    except KeyboardInterrupt:
        print('Stopped. The lines made so far are kept; run it again to go on.', flush=True)
        print('EXIT 130', flush=True)
        raise SystemExit(130)
    except BaseException:
        print('EXIT 1', flush=True)
        raise
    print('EXIT 0', flush=True)


def cmd_pack(a, work):
    if not os.path.exists(work.job):
        raise SystemExit('Read the game first:  voices extract --game "<your ULTIMA7 folder>"')
    to = os.path.abspath(a.to)
    made, missing = pack_to(work, to, a.narration)
    n = sum(1 for f in os.listdir(to) if f.endswith('.ogg'))
    print('Voice pack: %s\n  %d clips (%d new)%s' % (to, n, made,
                                                    ', %d waiting for lines not made yet' % missing if missing else ''))
    print('In the game: choose this folder for Voices on the first-start screen (or FOLDERS in the main\n'
          'menu), or set config/audio/speech/voiceover_path to it in exult.cfg.')


def cmd_all(a, work):
    if not os.path.exists(work.job) or a.game:
        if not a.game:
            raise SystemExit('Say where the game is:  --game "<your ULTIMA7 folder>"')
        extract(work, a.game)
    cmd_generate(a, work)


def cmd_studio(a, work):
    from . import studio
    studio.main(work, port=a.port, open_browser=not a.no_browser, listen=a.listen)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='voices', description=__doc__.split('\n')[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split('\n', 2)[2])
    ap.add_argument('--work', help='the work folder (default: work/ next to this program)')
    sub = ap.add_subparsers(dest='cmd', required=True, metavar='COMMAND')

    sub.add_parser('check', help='what this computer can do, and how far the work is')
    p = sub.add_parser('extract', help='read every line from the game')
    p.add_argument('--game', required=True, help='the Black Gate folder (the one with STATIC in it)')
    sub.add_parser('build', help='rebuild the job after editing work/cast.json by hand')

    def gen_opts(p):
        p.add_argument('--to', help='also keep the voice pack in this folder up to date')
        p.add_argument('--batch', type=int, default=0, help='lines at once (default: what fits the GPU)')
        p.add_argument('--tries', type=int, default=3, help='takes per line while Whisper mishears it')
        p.add_argument('--voices', help='only these voice ids, e.g. 1,3,4 (Iolo, Shamino, Dupre)')
        p.add_argument('--narration', action='store_true',
                       help='also the narration between quotes ("He ignores you."), in the narrator\'s voice')
    p = sub.add_parser('generate', help='speak every line not made yet')
    gen_opts(p)
    p = sub.add_parser('pack', help='build the voice pack the game plays')
    p.add_argument('--to', required=True, help='the folder to write it to')
    p.add_argument('--narration', action='store_true', help='with the narration (make it with generate --narration)')
    p = sub.add_parser('all', help='extract (when needed), generate and pack')
    p.add_argument('--game', help='the Black Gate folder')
    gen_opts(p)
    p = sub.add_parser('studio', help='open Voice Studio in the browser')
    p.add_argument('--port', type=int, default=7860)
    p.add_argument('--no-browser', action='store_true', help='do not open the browser')
    p.add_argument('--listen', action='store_true', help='serve on the network, not only this computer')

    a = ap.parse_args(argv)
    work = Work(a.work)
    if a.cmd == 'all' and not a.to:
        ap.error('all needs --to: the folder for the voice pack')
    {'check': cmd_check, 'extract': cmd_extract, 'build': cmd_build, 'generate': cmd_generate, 'pack': cmd_pack,
     'all': cmd_all, 'studio': cmd_studio}[a.cmd](a, work)


if __name__ == '__main__':
    main()
