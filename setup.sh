#!/bin/sh
# Set up Britannia Relit Voice Studio on Linux or macOS.
#
#     ./setup.sh
#
# Installs uv (a Python installer) when it is missing, then a private Python
# with everything the studio needs in .venv/ next to this file. Nothing else
# on the system is changed. Run it again to update; it is safe to repeat.
set -e
cd "$(dirname "$0")"

if ! command -v uv >/dev/null 2>&1; then
    echo "== Installing uv (https://docs.astral.sh/uv/)"
    curl -LsSf https://astral.sh/uv/install.sh | sh
    PATH="$HOME/.local/bin:$PATH"
fi

echo "== Python 3.12 in .venv"
uv venv --python 3.12 --allow-existing .venv

# PyTorch: the CUDA build for NVIDIA cards on Linux, the standard one on a Mac
# (it uses the Apple GPU through Metal).
case "$(uname -s)" in
Darwin)
    echo "== PyTorch for Apple Silicon"
    uv pip install --python .venv torch torchaudio
    ;;
*)
    if command -v nvidia-smi >/dev/null 2>&1; then
        echo "== PyTorch for NVIDIA (CUDA 12.8)"
        uv pip install --python .venv torch torchaudio --index-url https://download.pytorch.org/whl/cu128
    else
        echo "!! No NVIDIA card found (nvidia-smi is missing). Installing the CPU build:"
        echo "!! it works, but making the whole game's voices this way takes weeks."
        uv pip install --python .venv torch torchaudio --index-url https://download.pytorch.org/whl/cpu
    fi
    ;;
esac

echo "== The voice models' libraries and the studio"
uv pip install --python .venv -e .

echo
.venv/bin/python -m relit_voices check
echo
echo "Done. Next:  ./voices extract --game \"/path/to/ULTIMA7\""
echo "        or:  ./voices studio"
