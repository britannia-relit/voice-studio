"""Which processor the models run on, in what precision, and how many lines
fit in a batch.

    NVIDIA (CUDA)   bfloat16 on RTX 30 series and newer, float16 before that
    Apple (Metal)   float16, on the GPU part of an M1 or newer
    CPU             float32; works, but a line takes a minute or more

RELIT_VOICES_DEVICE=cuda:1 / mps / cpu overrides the choice.
"""
import functools, os

import torch

_dev = None


def device():
    global _dev
    if _dev is None:
        want = os.environ.get('RELIT_VOICES_DEVICE')
        if want:
            _dev = want
        elif torch.cuda.is_available():
            _dev = 'cuda:0'
        elif getattr(torch.backends, 'mps', None) and torch.backends.mps.is_available():
            _dev = 'mps'
        else:
            _dev = 'cpu'
    return _dev


def kind():
    d = device()
    return 'cuda' if d.startswith('cuda') else d


def dtype():
    """The speech models' precision."""
    k = kind()
    if k == 'cuda':
        # Turing (RTX 20) emulates bfloat16, slowly: half precision there.
        return torch.bfloat16 if torch.cuda.is_bf16_supported(including_emulation=False) else torch.float16
    if k == 'mps':
        return torch.float16
    return torch.float32


def asr_dtype():
    return torch.float32 if asr_device() == 'cpu' else torch.float16


def empty_cache():
    k = kind()
    if k == 'cuda':
        torch.cuda.empty_cache()
    elif k == 'mps':
        torch.mps.empty_cache()


def memory_gb():
    """The memory the models can use: the card's on NVIDIA, about two thirds
    of the Mac's (the GPU shares it with everything else)."""
    k = kind()
    if k == 'cuda':
        return torch.cuda.get_device_properties(device()).total_memory / 2 ** 30
    try:
        import psutil
        total = psutil.virtual_memory().total / 2 ** 30
    except ImportError:
        total = 16
    return total * (0.66 if k == 'mps' else 0.5)


def free_gb():
    """What is free now (other programs, the desktop, a game, hold some)."""
    if kind() == 'cuda':
        return torch.cuda.mem_get_info(device())[0] / 2 ** 30
    return memory_gb()


def name():
    k = kind()
    if k == 'cuda':
        return torch.cuda.get_device_name(device())
    if k == 'mps':
        import platform
        return 'Apple GPU (%s)' % (platform.processor() or 'arm64')
    return 'CPU only'


# Measured on an RTX 2070 (float16): the cloning model 3.9 GB; generating
# one line +0.5 GB, two +0.9 GB (in the same time as one); Whisper
# large-v3-turbo 1.5 GB, small.en 0.5 GB. Batch 8 with turbo took about
# 23 GB on an RTX 5090 (bfloat16, long lines batched together).
ASR_BIG, ASR_SMALL = 'openai/whisper-large-v3-turbo', 'openai/whisper-small.en'


@functools.lru_cache(None)    # decided before the models take their share
def asr_model():
    """Whisper checks every line: the big one when there is room for it."""
    env = os.environ.get('RELIT_VOICES_ASR')
    if env:
        return env
    return ASR_BIG if kind() != 'cpu' and free_gb() >= 9 else ASR_SMALL


@functools.lru_cache(None)
def asr_device():
    """Whisper beside the speech model on the GPU when both fit (about 6 GB
    free), else on the CPU (a second or two a line)."""
    if kind() == 'cpu' or kind() == 'cuda' and free_gb() < 6:
        return 'cpu'
    return device()


@functools.lru_cache(None)
def default_batch():
    """Lines generated at once."""
    if kind() == 'cpu':
        return 1
    gb = free_gb()
    for need, batch in ((28, 8), (20, 6), (14, 4), (5.5, 2)):
        if gb >= need:
            return batch
    return 1


def describe():
    free = ' (%.1f free)' % free_gb() if kind() == 'cuda' else ''
    where = ' on the CPU' if asr_device() == 'cpu' and kind() != 'cpu' else ''
    return '%s · %s · %.0f GB%s · batch %d · check with %s%s' % (
        name(), str(dtype()).replace('torch.', ''), memory_gb(), free, default_batch(), asr_model().split('/')[-1],
        where)
