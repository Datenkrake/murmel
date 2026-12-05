"""Local STT via sherpa-onnx + Parakeet (int8, CPU-only): parakeet-primeline
for German, or NVIDIA's Parakeet TDT 0.6B v3 for 25 European languages
(English, Polish, French … found by itself). Both are the same size and
speed; MODELS lists them, select() picks the one in use (config "model").

Offline transducer. Loads once at first use, warmed up so subsequent decodes
have consistent latency. Not thread-safe over a single recognizer instance —
we serialize decode calls with a lock; for single-user dictation that's fine.
"""
import os
import threading
import time
from typing import Callable, Optional

import numpy as np

import core
from i18n import tr

# huggingface_hub warns on Windows that its cache cannot use symlinks; we
# download straight into MODEL_DIR, so the cache layout does not matter.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
# Its progress bars go nowhere useful: the GUI watches the folder instead,
# and under pythonw.exe there is no console to draw them on (issue #20).
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
# The hub gives up after 10 s without data by default, which a slow link exceeds.
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")

# Each revision is pinned, so users always get the exact bits we tested against.
MODELS = {
    "parakeet-primeline-int8": {
        "dir": "parakeet-primeline-onnx",
        "repo": "flozen1981/parakeet-primeline-onnx",
        "revision": "d548e25b9bfe559aa274f361892dc4ed5d64743a",
        "files": ["encoder.int8.onnx",
                  "encoder.int8.onnx.data",   # the 621 MB weight blob — MUST be next to encoder.int8.onnx
                  "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"],
        "bytes": 650_000_000,     # for the progress bar when the hub cannot be asked for the sizes
    },
    "parakeet-tdt-0.6b-v3-int8": {
        "dir": "parakeet-tdt-0.6b-v3-int8",
        "repo": "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
        "revision": "ed5d745623472f97cfc2e6c2916ee248798fc5a8",
        "files": ["encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"],
        "bytes": 671_000_000,
    },
}
DEFAULT_MODEL = "parakeet-primeline-int8"
MULTILINGUAL_MODEL = "parakeet-tdt-0.6b-v3-int8"


def model_dir(model: str = "") -> "core.Path":
    return core.DATA_DIR / "models" / MODELS[_known(model)]["dir"]


def _known(model: str = "") -> str:
    model = model or _current
    return model if model in MODELS else DEFAULT_MODEL


def select(model: str) -> str:
    """Use this model from now on (an unknown name: the German one)."""
    global _current, MODEL_DIR, MODEL_REPO, MODEL_REVISION, MODEL_FILES, MODEL_BYTES
    _current = model if model in MODELS else DEFAULT_MODEL
    m = MODELS[_current]
    MODEL_DIR = model_dir(_current)
    MODEL_REPO, MODEL_REVISION, MODEL_FILES, MODEL_BYTES = m["repo"], m["revision"], m["files"], m["bytes"]
    return _current


_current = DEFAULT_MODEL
MODEL_DIR = MODEL_REPO = MODEL_REVISION = MODEL_FILES = MODEL_BYTES = None
select(DEFAULT_MODEL)
TARGET_SR = 16000
DEFAULT_THREADS = 4
TARGET_PEAK = 0.5   # quiet pieces are raised to this peak before decoding
MAX_GAIN = 30.0     # but never amplified more than this, so room noise stays noise


def model_installed(model: str = "") -> bool:
    model = _known(model)
    return all((model_dir(model) / f).exists() for f in MODELS[model]["files"])


def model_size_bytes(model: str = "") -> int:
    """Total size of the model files, from the hub; its "bytes" when offline."""
    m = MODELS[_known(model)]
    try:
        from huggingface_hub import HfApi
        infos = HfApi().get_paths_info(m["repo"], m["files"], revision=m["revision"])
        total = sum(getattr(i, "size", 0) or 0 for i in infos)
        return total or m["bytes"]
    except Exception:
        return m["bytes"]


def download_model(progress_cb: Optional[Callable[[str], None]] = None,
                   fraction_cb: Optional[Callable[[Optional[float]], None]] = None, model: str = "") -> None:
    """Download the pinned revision of the model ("" the one in use) from
    HuggingFace into its folder.

    Blocks. Raises RuntimeError on failure. `progress_cb(msg)` gets status
    lines with bytes, speed and time left; `fraction_cb(0..1 or None)` feeds a
    progress bar.
    """
    try:
        from huggingface_hub import snapshot_download
    except ImportError as e:
        raise RuntimeError(
            "huggingface_hub is not installed — run: pip install huggingface_hub"
        ) from e
    model = _known(model)
    m, folder = MODELS[model], model_dir(model)
    folder.mkdir(parents=True, exist_ok=True)
    if progress_cb:
        progress_cb(tr("Downloading model (~640 MB, one-time) ..."))
    meter = core.ProgressMeter(tr("Model"), progress_cb, fraction_cb)
    core.run_watching_folder(
        lambda: snapshot_download(
            repo_id=m["repo"],
            revision=m["revision"],
            local_dir=str(folder),
            allow_patterns=m["files"],
            etag_timeout=60,
        ),
        folder, model_size_bytes(model), meter,
    )
    if progress_cb:
        progress_cb(tr("Model downloaded."))


class LocalRecognizer:
    """Wraps sherpa_onnx.OfflineRecognizer with async load + warmup + decode lock."""

    def __init__(self, num_threads: int, model: str = "", biased: bool = False):
        """biased: decode with beam search, which can prefer the learned
        words (hotwords); a little slower, so only while there are any."""
        self.num_threads = num_threads
        self.model = _known(model)
        self.biased = biased
        self._recognizer = None
        self._decode_lock = threading.Lock()
        self._ready = threading.Event()
        self._load_error: Optional[Exception] = None
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self) -> None:
        t0 = time.monotonic()
        try:
            import sherpa_onnx
            folder = model_dir(self.model)
            rec = sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(folder / "encoder.int8.onnx"),
                decoder=str(folder / "decoder.int8.onnx"),
                joiner=str(folder / "joiner.int8.onnx"),
                tokens=str(folder / "tokens.txt"),
                model_type="nemo_transducer",
                num_threads=self.num_threads,
                **({"decoding_method": "modified_beam_search", "max_active_paths": BEAM_PATHS,
                    "hotwords_score": HOTWORD_SCORE, "modeling_unit": "bpe", "bpe_vocab": bpe_vocab(self.model)}
                   if self.biased else {"decoding_method": "greedy_search"}),
            )
            # Warmup: two 1-second silences. First real decode is ~2x slower
            # without this, and the user is waiting on the first one.
            for _ in range(2):
                s = rec.create_stream()
                s.accept_waveform(TARGET_SR, np.zeros(TARGET_SR, dtype=np.float32))
                rec.decode_stream(s)
            self._recognizer = rec
            core.log.info("recognizer %s ready (%d threads) in %.1fs", self.model, self.num_threads,
                          time.monotonic() - t0)
        except Exception as e:
            self._load_error = e
        finally:
            self._ready.set()

    def is_ready(self) -> bool:
        return self._ready.is_set() and self._recognizer is not None

    def wait_ready(self, timeout: Optional[float] = None) -> bool:
        return self._ready.wait(timeout)

    def transcribe(self, audio: np.ndarray) -> str:
        """Take int16 mono 16 kHz audio (shape (N,) or (N, 1)), return text."""
        self._ready.wait()
        if self._recognizer is None:
            raise RuntimeError(f"local recognizer failed to load: {self._load_error}")
        if audio.ndim > 1:
            audio = audio.squeeze()
        # sherpa-onnx wants float32 in [-1, 1]
        if audio.dtype != np.float32:
            audio = audio.astype(np.float32) / 32768.0
        parts = []
        with self._decode_lock:
            for chunk in _split(audio):
                text = self._decode(chunk)
                # The model now and then returns nothing for a long piece that
                # clearly holds speech; shorter pieces of the same audio decode.
                if not text and len(chunk) > RETRY_CHUNK_S * TARGET_SR:
                    text = " ".join(t for t in map(self._decode, _split(chunk, RETRY_CHUNK_S)) if t)
                parts.append(text)
        return " ".join(p for p in parts if p)

    def transcribe_part(self, audio: np.ndarray, keep_from: int, keep_to: int) -> str:
        """The words spoken between sample keep_from and keep_to of audio
        (float32, one dimension). The audio around them is decoded too, as
        context: the model then knows a sentence goes on after keep_to (no
        full stop there) and began before keep_from (no capital letter)."""
        self._ready.wait()
        if self._recognizer is None:
            raise RuntimeError(f"local recognizer failed to load: {self._load_error}")
        lo, hi = keep_from / TARGET_SR, keep_to / TARGET_SR
        with self._decode_lock:
            r = self._result(audio)
        return "".join(tok for tok, t in zip(r.tokens, r.timestamps) if lo <= t < hi).strip()

    def _decode(self, chunk: np.ndarray) -> str:
        return self._result(chunk).text.strip()

    def transcribe_with(self, audio: np.ndarray, hotwords: str) -> str:
        """Decode with these hotwords instead of the learned ones (the check
        after learning a word); only on a biased recognizer."""
        self._ready.wait()
        if self._recognizer is None:
            raise RuntimeError(f"local recognizer failed to load: {self._load_error}")
        audio = audio.reshape(-1)
        if audio.dtype != np.float32:
            audio = audio.astype(np.float32) / 32768.0
        with self._decode_lock:
            return self._result(audio, hotwords).text.strip()

    def _result(self, chunk: np.ndarray, hotwords: Optional[str] = None):
        # Quiet input (speech around -45 dBFS, peak ~0.03) comes back empty
        # as a whole; the same audio raised to a peak of 0.5 decodes in full.
        peak = float(np.abs(chunk).max()) if len(chunk) else 0.0
        if 0.0 < peak < TARGET_PEAK:
            chunk = chunk * min(TARGET_PEAK / peak, MAX_GAIN)
        if self.biased:
            s = self._recognizer.create_stream(_hotwords if hotwords is None else hotwords)
        else:
            s = self._recognizer.create_stream()
        s.accept_waveform(TARGET_SR, chunk)
        self._recognizer.decode_stream(s)
        return s.result


# The encoder fails outright on more than 400 s of audio ("Attempting to
# broadcast an axis ...") and its memory grows quadratically before that
# (180 s ≈ 3.5 GB), so long dictations are decoded in pieces. ONNX Runtime
# also keeps the working memory of the longest piece it has decoded (+400 MB
# after 27 s, +1.7 GB after 81 s), so pieces stay at 30 s.
MAX_CHUNK_S = 30
RETRY_CHUNK_S = 20  # piece length for the second pass over a piece that came back empty
_SEARCH_S = 15      # look for a pause in the last part of each piece
_WIN_S = 0.4


def _split(audio: np.ndarray, max_s: float = MAX_CHUNK_S):
    """Yield pieces of at most max_s, cut at the quietest spot near the end."""
    search_s = min(_SEARCH_S, max_s / 2)
    max_n, search_n, win_n = (int(x * TARGET_SR) for x in (max_s, search_s, _WIN_S))
    while len(audio) > max_n:
        tail = audio[max_n - search_n:max_n]
        n_win = len(tail) // win_n
        energy = (tail[:n_win * win_n].reshape(n_win, win_n) ** 2).mean(axis=1)
        cut = max_n - search_n + int(energy.argmin()) * win_n + win_n // 2
        yield audio[:cut]
        audio = audio[cut:]
    yield audio


# Pauses: stretches that are quiet compared with the speech of the same
# recording. Measured with 35 s, 2 min and 5 min of dictation: pieces of about
# 15 s cut in such pauses decode with no more wrong words than one pass, and
# three recognizers side by side finish in under half the time.
_PAUSE_FRAME_S = 0.05
_PAUSE_MIN_S = 0.25
_PAUSE_LEVEL = 0.04     # of the 95th percentile of the frame levels


def pauses(audio: np.ndarray) -> list:
    """Sample positions in the middle of every pause of at least _PAUSE_MIN_S.
    audio: float32 or int16, one dimension."""
    frame = int(_PAUSE_FRAME_S * TARGET_SR)
    n = len(audio) // frame
    if n < 2:
        return []
    frames = audio[:n * frame].astype(np.float32).reshape(n, frame)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    quiet = rms < _PAUSE_LEVEL * np.percentile(rms, 95)
    need = int(round(_PAUSE_MIN_S / _PAUSE_FRAME_S))
    out, start = [], None
    for i in range(n + 1):
        q = i < n and bool(quiet[i])
        if q and start is None:
            start = i
        elif not q and start is not None:
            if i - start >= need:
                out.append((start + i) // 2 * frame)
            start = None
    return out


def split_at_pauses(audio: np.ndarray, target_s: float = 15.0, max_s: float = 45.0) -> list:
    """Pieces of about target_s, cut only where the speaker pauses. A piece
    grows up to max_s to reach a pause; where there is none it stays as long
    as it is (the caller cuts those by level)."""
    marks = pauses(audio)
    lo, want, hi, rest = (int(x * TARGET_SR) for x in (4.0, target_s, max_s, 3.0))
    pieces, last = [], 0
    while len(audio) - last > want * 1.4:
        near = [p for p in marks if last + lo < p <= last + hi and len(audio) - p > rest]
        if not near:
            later = [p for p in marks if p > last + hi and len(audio) - p > rest]
            if not later:
                break
            near = later[:1]
        cut = min(near, key=lambda p: abs(p - last - want))
        pieces.append(audio[last:cut])
        last = cut
    pieces.append(audio[last:])
    return pieces


# Two recognizers: the first decodes what is left when a take ends, the
# second decodes the take's earlier pieces while the person still speaks
# (LiveTake). Each holds its own copy of the model (~1.3 GB).
_instances: list = [None, None]
_instance_lock = threading.Lock()


def _get(slot: int, num_threads: int) -> LocalRecognizer:
    """The recognizer in slot, (re)built when the thread count or the model
    in use (select) changed: sherpa-onnx fixes both when it loads."""
    with _instance_lock:
        rec = _instances[slot]
        if (rec is None or rec.num_threads != num_threads or rec.model != _current
                or rec.biased != bool(_hotwords)):
            rec = _instances[slot] = LocalRecognizer(num_threads, biased=bool(_hotwords))
        return rec


def get_recognizer(num_threads: int = DEFAULT_THREADS) -> LocalRecognizer:
    return _get(0, num_threads)


def get_live_recognizer(num_threads: int = DEFAULT_THREADS) -> LocalRecognizer:
    return _get(1, num_threads)


def preload(num_threads: int = DEFAULT_THREADS) -> LocalRecognizer:
    """Start loading both recognizers in the background, so neither the first
    dictation nor the first long one waits for a model."""
    get_live_recognizer(num_threads)
    return get_recognizer(num_threads)


# Decoding while the person speaks: once LIVE_PIECE_S are waiting, the piece
# up to the latest pause is decoded on the second recognizer. When the take
# ends only the rest is left, so a long take is out as fast as a short one.
# Each piece is decoded with LIVE_CONTEXT_S of the audio before and after
# it, and only its own words are kept: cut in a pause, a piece alone ends
# with a full stop and starts with a capital letter, mid-sentence too.
LIVE_PIECE_S = 10.0     # shortest piece decoded during the take (shorter: less context, more errors)
LIVE_CONTEXT_S = 4.0     # measured: 2 s left 12 of 24 cuts as one pass would, 4 s 16, 6 s 13, 8 s 14
LIVE_POLL_S = 0.5


class LiveTake:
    """Decodes a running take piece by piece. read() returns the take's audio
    so far (int16, grows from the end); finish() returns the whole text, or
    None when a piece failed and the caller should decode the take itself."""

    def __init__(self, read: Callable[[], Optional[np.ndarray]], rec: LocalRecognizer):
        self._read = read
        self._rec = rec
        self._lock = threading.Lock()
        self._stopped = False
        self._claimed = 0        # samples handed to the recognizer so far
        self._texts: list = []
        self._failed = False
        self._idle = threading.Event()   # no piece is being decoded: finish() need not wait
        self._idle.set()
        # One decode at a time on this recognizer: a piece or a preview. A
        # piece waits for a preview before it claims its audio; finish() waits
        # only for a claimed piece, never for a preview (its text is not kept).
        self._busy = threading.Lock()
        self._wake = threading.Event()
        self._polls = 0
        self._thread = threading.Thread(target=self._run, daemon=True, name="live-take")
        self._thread.start()

    def _run(self) -> None:
        while not self._wake.wait(LIVE_POLL_S):
            self._polls += 1
            if not self._rec.is_ready():
                continue
            audio = self._read()
            if audio is None:
                continue
            start = self._claimed
            samples = audio.reshape(-1).astype(np.float32) / 32768.0
            cut = next_cut(samples[start:])
            if cut is None:
                continue
            with self._busy:
                with self._lock:
                    if self._stopped:
                        return
                    self._claimed = start + cut
                    self._idle.clear()
                try:
                    self._texts.append(self._part(samples, start, start + cut))
                except Exception:
                    core.log.exception("decoding a piece during the take failed")
                    self._failed = True
                    return
                finally:
                    self._idle.set()

    def cancel(self) -> None:
        with self._lock:
            self._stopped = True
        self._wake.set()

    def finish(self, audio: np.ndarray, rec: LocalRecognizer) -> Optional[str]:
        """The text of the whole take: the pieces decoded so far, the rest
        decoded now on rec, side by side with a piece still running."""
        self.cancel()
        samples = audio.reshape(-1)
        start = self._claimed
        if not start:
            tail = rec.transcribe(samples)
        elif len(samples) - start > MAX_CHUNK_S * TARGET_SR:      # nobody paused: no context then
            tail = rec.transcribe(samples[start:])
        else:
            tail = self._part(samples.astype(np.float32) / 32768.0, start, len(samples), rec)
        self._idle.wait()           # a piece that claimed its audio; a preview is not waited for
        if self._failed:
            return None
        return " ".join(t for t in [*self._texts, tail] if t)

    def preview(self, done: Callable[[str], None]) -> bool:
        """Decode all heard so far in the background and hand the text to
        done(text), unless the take ends first. Only what the pieces decoded
        and the rest of the audio once more: the pieces, and so the take's
        own text, stay as they are. False (nothing started) while the
        recognizer is loading or busy with a piece or the last preview."""
        if self._stopped or not self._rec.is_ready() or not self._busy.acquire(blocking=False):
            return False
        threading.Thread(target=self._preview, args=(done,), daemon=True, name="live-preview").start()
        return True

    def _preview(self, done: Callable[[str], None]) -> None:
        try:
            if self._stopped:
                return
            audio = self._read()
            if audio is None:
                return
            samples = audio.reshape(-1)
            start, texts = self._claimed, list(self._texts)
            if len(samples) - start > MAX_CHUNK_S * TARGET_SR:   # nobody paused for long: no context
                tail = self._rec.transcribe(samples[start:])
            elif len(samples) > start:
                tail = self._part(samples.astype(np.float32) / 32768.0, start, len(samples))
            else:
                tail = ""
        except Exception:
            core.log.exception("the preview during the take failed")
            return
        finally:
            self._busy.release()
        if not self._stopped:
            done(" ".join(t for t in [*texts, tail] if t))

    def _part(self, samples: np.ndarray, start: int, end: int, rec=None) -> str:
        """The words between start and end, decoded with the context around them."""
        ctx = int(LIVE_CONTEXT_S * TARGET_SR)
        lo = max(0, start - ctx)
        return (rec or self._rec).transcribe_part(samples[lo:end + ctx], start - lo, end - lo)

    @property
    def pieces(self) -> int:
        return len(self._texts)


def next_cut(samples: np.ndarray, piece_s: float = LIVE_PIECE_S) -> Optional[int]:
    """Where to end the next piece of a running take: the latest pause at
    least piece_s in, with LIVE_CONTEXT_S heard after it. None while there
    is no such pause yet. samples: float32, one dimension."""
    lo, edge = int(piece_s * TARGET_SR), int(LIVE_CONTEXT_S * TARGET_SR)
    if len(samples) < lo + edge:
        return None
    marks = [m for m in pauses(samples) if lo <= m <= len(samples) - edge]
    return marks[-1] if marks else None


# ---------------------------------------------------------------------------
# Learned words (hotwords): the recognizer can prefer them a little. Measured
# with Parakeet: clearly spoken other words stay as they are up to a bonus of
# 8, so the risk is low; whether a word gains is checked on its own take when
# it is learned (learn.find_bonus), and only words that gain are preferred.
# Preferring needs beam search (10-25 % slower), so it runs only then.
HOTWORD_SCORE = 2.0
HOTWORD_STEPS = (1.5, 3.0, 4.5, 6.0)
BEAM_PATHS = 4

_hotwords = ""           # sherpa-onnx hotwords text, one phrase per line: "Datenkrake :3"


def bpe_vocab(model: str = "") -> str:
    """The model's pieces as a SentencePiece vocabulary, so sherpa-onnx can
    split a learned word into them itself. The model ships only tokens.txt;
    the order of its pieces stands in for their scores."""
    model = _known(model)
    path = model_dir(model).parent / f"{MODELS[model]['dir']}.bpe.vocab"
    if not path.exists():
        lines = []
        for line in (model_dir(model) / "tokens.txt").read_text(encoding="utf-8").splitlines():
            piece, _, idx = line.rpartition(" ")
            if piece:
                lines.append(f"{piece}\t{-float(idx):.1f}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def hotwords_text(words) -> str:
    """words: (phrase, bonus) pairs -> the hotwords text for sherpa-onnx."""
    return "\n".join(f"{' '.join(p.split())} :{b:g}" for p, b in words if p and p.strip())


def set_hotwords(words) -> None:
    """The preferred words for every decode from now on; switching between
    none and some rebuilds the recognizers (beam search or not)."""
    global _hotwords
    _hotwords = hotwords_text(words)
