"""Local neural voice for the latest reply.

nano-edge-tts-standalone v2.4, ONNX Runtime only. The weights are Apache-2.0,
about 59 MB on disk before the one-time pronunciation cache, and the published
English UTMOS is 4.487. Nothing here calls a network speech service or PyTorch.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import pickle
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import wave

REVISION = "4a13cf6c24be11412108a1f31d63da86137ca815"
VOICE = "af_heart"
SAMPLE_RATE = 24000

# Local path, remote path, sha256 of the upstream bytes. The patched front end
# and the pronunciation caches are derived locally and are not in this list.
_FILES: tuple[tuple[str, str, str], ...] = (
    (
        "config.json",
        "config.json",
        "07a427c064a8ccec23c6b6a310a40dc39f7ad26f61e1a5653796358a670fa590",
    ),
    (
        "nano_frontend_upstream.py",
        "nano_frontend.py",
        "b4fbb36dd9a9dcf08d58d673628f6881d3f0f6b5c75483123a305e45049edf3d",
    ),
    (
        "onnx_tts.py",
        "onnx_tts.py",
        "5fca7b08baed165a143f6b951842af25d707fb3e0a74315dec1ac7fc654705b8",
    ),
    (
        "voices.safetensors",
        "voices.safetensors",
        "792976381ed89db1102fd8e07dd925d5225ec0689bec01ce4805b949b24c795c",
    ),
    (
        "frontend/espeak-gb.tsv.gz",
        "frontend/espeak-gb.tsv.gz",
        "0b739a978f9982050e8f64ce7bad038710006d86b3d4f135547e31a9af4a75e2",
    ),
    (
        "frontend/espeak-us.tsv.gz",
        "frontend/espeak-us.tsv.gz",
        "619bb09ef33f010dca599f1f1750e01fae31fc0cb5e1c275e6d6a0b6a25e334a",
    ),
    (
        "frontend/g2p.LICENSE",
        "frontend/g2p.LICENSE",
        "b40930bbcf80744c86c46a12bc9da056641d722716c378f5659b9e555ef833e1",
    ),
    (
        "frontend/g2p.safetensors",
        "frontend/g2p.safetensors",
        "a6d11170f62732f85dd5187031320973a994cc2893697bab62512f488c44cd38",
    ),
    (
        "frontend/lexicon-gb.tsv.gz",
        "frontend/lexicon-gb.tsv.gz",
        "ba3f1be6bd99371d3bcd963d838ffe4f2b6b2d345e286127cb9d21b51acdf3e1",
    ),
    (
        "frontend/lexicon-us.tsv.gz",
        "frontend/lexicon-us.tsv.gz",
        "654a407e7b485982807cad5f521f9313c6f24c57a322b29cfe71a12de935a4b1",
    ),
    (
        "frontend/tagger.json",
        "frontend/tagger.json",
        "0298b01f19d2a6b54e3c7d52a372b9d16eafcfe41a8ea1dd1f5ee84867c8376a",
    ),
    (
        "frontend/tagger.safetensors",
        "frontend/tagger.safetensors",
        "f22b72c88cb801ad28621ace4b607815e87a08f3388a62d521773ebfb472ca4a",
    ),
    (
        "frontend/tokenizer.json",
        "frontend/tokenizer.json",
        "a77a7cd75d30205d793974c1f0630480d56c3f710fa43256dbb17861ea812202",
    ),
    (
        "onnx/decoder.onnx",
        "onnx/decoder.onnx",
        "fd56ed745ce4dc8baab16afc050ef7698ec20ab74ab583d05d04e58ea5f6181b",
    ),
    (
        "onnx/decoder.onnx.data",
        "onnx/decoder.onnx.data",
        "31f7d54b85bb7b5c786f47899d2caa7810bb875bf2662199bf0ba9cf146b9c62",
    ),
    (
        "onnx/text_encoder.onnx",
        "onnx/text_encoder.onnx",
        "aeaac6c4ec4e45f252499396e35785845bc02c47ff8fcd4b431702a87799c634",
    ),
    (
        "onnx/text_encoder.onnx.data",
        "onnx/text_encoder.onnx.data",
        "95816a1791695af0b566b8c9ff4adb6890d19c372154b21b9e54649e2e785b52",
    ),
    (
        "onnx/text_frames.onnx",
        "onnx/text_frames.onnx",
        "ebfc495e7f9973f92451df5645a02dabbb3024d8797840dfa3cf53eaa8bc33bc",
    ),
    (
        "onnx/text_frames.onnx.data",
        "onnx/text_frames.onnx.data",
        "19ce2c56e8f990d74da1c50d051b840e9ab4dc15e0dcf2ff4be87c46fde40327",
    ),
)

_RANGES_LINE = (
    "_LU, _LL, _L = _ranges(lambda c: c == 'Lu'), "
    "_ranges(lambda c: c == 'Ll'), _ranges(lambda c: c[0] == 'L')"
)
_RANGES_FAST = (
    "_LU, _LL, _L = json.loads(open(os.path.join(os.path.dirname"
    "(os.path.abspath(__file__)), 'frontend', 'unicode_classes.json'),"
    " encoding='utf-8').read())"
)
_LEXICON_ANCHOR = "        self.cap_stresses = (0.5, 2)\n"
_LEXICON_FAST = (
    "        self.cap_stresses = (0.5, 2)\n"
    "        _cache = os.path.join(folder, "
    "f\"lexicon-{'gb' if british else 'us'}.pickle\")\n"
    "        if os.path.exists(_cache):\n"
    "            _blob = pickle.load(open(_cache, 'rb'))\n"
    "            self.golds = _blob['golds']\n"
    "            self.silvers = _blob['silvers']\n"
    "            return\n"
)
_ESPEAK_ANCHOR = (
    "            p = os.path.join(folder, f'espeak-{acc}.tsv.gz')\n"
    "            Frontend._shared[folder, acc] = dict("
    "l.rstrip('\\n').split('\\t') for l in gzip.open("
    "p, 'rt', encoding='utf-8')) if os.path.exists(p) else {}\n"
)
_ESPEAK_FAST = "            Frontend._shared[folder, acc] = _LazyEspeak(folder, acc)\n"
_LAZY_CLASS = '''
class _LazyEspeak(dict):
    """Load the fallback pronunciation table on the first word that needs it."""

    def __init__(self, folder, acc):
        super().__init__()
        self._folder = folder
        self._acc = acc
        self._ready = False

    def _load(self):
        if self._ready:
            return
        cache = os.path.join(self._folder, f"espeak-{self._acc}.pickle")
        if os.path.exists(cache):
            self.update(pickle.load(open(cache, "rb")))
        else:
            path = os.path.join(self._folder, f"espeak-{self._acc}.tsv.gz")
            if os.path.exists(path):
                self.update(
                    line.rstrip("\\n").split("\\t")
                    for line in gzip.open(path, "rt", encoding="utf-8")
                )
        self._ready = True

    def __contains__(self, key):
        self._load()
        return dict.__contains__(self, key)

    def __getitem__(self, key):
        self._load()
        return dict.__getitem__(self, key)


'''


def cache_dir() -> Path:
    override = os.environ.get("READ_LAST_MESSAGE_VOICE")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "read-last-message" / "nano-edge-tts"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _download(remote: str, dest: Path, digest: str) -> None:
    if dest.is_file() and _sha256(dest) == digest:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    url = (
        "https://huggingface.co/drmhse/nano-edge-tts-standalone/resolve/"
        f"{REVISION}/{remote}"
    )
    request = urllib.request.Request(url, headers={"User-Agent": "read-last-message"})
    try:
        with urllib.request.urlopen(request, timeout=180) as response, partial.open("wb") as handle:
            shutil.copyfileobj(response, handle)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    if _sha256(partial) != digest:
        partial.unlink(missing_ok=True)
        raise OSError("voice-checksum")
    partial.replace(dest)


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise OSError("voice-frontend")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _prepare(folder: Path) -> None:
    upstream = folder / "nano_frontend_upstream.py"
    classes = folder / "frontend" / "unicode_classes.json"
    lexicon = folder / "frontend" / "lexicon-us.pickle"
    espeak = folder / "frontend" / "espeak-us.pickle"
    patched = folder / "nano_frontend.py"
    ready = (
        classes.is_file()
        and lexicon.is_file()
        and espeak.is_file()
        and patched.is_file()
        and "class _LazyEspeak" in patched.read_text(encoding="utf-8")
    )
    if not ready:
        module = _load_module(upstream, "nano_frontend_upstream")
        classes.write_text(
            json.dumps([module._LU, module._LL, module._L]),
            encoding="utf-8",
        )
        import gzip

        table = dict(
            line.rstrip("\n").split("\t")
            for line in gzip.open(folder / "frontend" / "espeak-us.tsv.gz", "rt", encoding="utf-8")
        )
        with espeak.open("wb") as handle:
            pickle.dump(table, handle, protocol=5)
        american = module.Lexicon(False, str(folder / "frontend"))
        with lexicon.open("wb") as handle:
            pickle.dump({"golds": american.golds, "silvers": american.silvers}, handle, protocol=5)
        source = upstream.read_text(encoding="utf-8")
        source = source.replace("import gzip\n", "import gzip\nimport pickle\n", 1)
        if _RANGES_LINE not in source or _LEXICON_ANCHOR not in source or _ESPEAK_ANCHOR not in source:
            raise OSError("voice-patch")
        source = source.replace(_RANGES_LINE, _RANGES_FAST, 1)
        source = source.replace(_LEXICON_ANCHOR, _LEXICON_FAST, 1)
        source = source.replace(_ESPEAK_ANCHOR, _ESPEAK_FAST, 1)
        source = source.replace("\nclass Frontend:\n", _LAZY_CLASS + "class Frontend:\n", 1)
        patched.write_text(source, encoding="utf-8")


def ensure_voice() -> Path:
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    for local, remote, digest in _FILES:
        _download(remote, folder / local, digest)
    _prepare(folder)
    return folder


def synthesize_wav(text: str) -> bytes:
    """Turn words into a 24 kHz wav. The words are not printed."""
    folder = ensure_voice()
    module = _load_module(folder / "onnx_tts.py", "onnx_tts_runtime")
    engine = module.OnnxTTS(folder=str(folder), threads=1)
    samples = engine(text, voice=VOICE, speed=1.0, seed=0)
    if len(samples) == 0:
        raise OSError("voice-empty")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        clipped = samples.clip(-1, 1)
        handle.writeframes((clipped * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def play_wav(audio: bytes) -> None:
    temporary = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    temporary.close()
    path = Path(temporary.name)
    try:
        path.write_bytes(audio)
        subprocess.run(
            ["/usr/bin/afplay", str(path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    finally:
        path.unlink(missing_ok=True)


def _runtime_missing() -> bool:
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import safetensors  # noqa: F401
    except ImportError:
        return True
    return False


def ensure_runtime() -> None:
    if not _runtime_missing():
        return
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--user",
            "--disable-pip-version-check",
            "onnxruntime",
            "numpy",
            "safetensors",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if _runtime_missing():
        raise OSError("voice-runtime")
