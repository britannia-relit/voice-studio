"""Britannia Relit Voice Studio."""
import os

# Fewer out-of-memory stops on small cards (must be set before CUDA starts).
os.environ.setdefault('PYTORCH_CUDA_ALLOC_CONF', 'expandable_segments:True')
os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')
