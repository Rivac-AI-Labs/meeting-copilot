"""Live audio capture (mic + system sound) and local speech recognition."""

import collections
import concurrent.futures
import difflib
import queue
import re
import threading
import time

import numpy as np
import pyaudiowpatch as pyaudio

RATE = 16000
PARAKEET = "nemo-parakeet-tdt-0.6b-v2"

# Tech words speech models split or mishear, and filler sounds. Applied to every line.
FIXES = [(re.compile(p, re.I), r) for p, r in (
    (r"\b(?:uh+|um+|uhm|erm|hmm+|mm+)\b[,.]?\s*", ""),
    (r"\bfast ?-?api\b", "FastAPI"),
    (r"\blang ?-?graph\b|\blangraph\b", "LangGraph"),
    (r"\blang ?-?chain\b", "LangChain"),
    (r"\blang ?-?smith\b", "LangSmith"),
    (r"\bllama ?-?index\b", "LlamaIndex"),
    (r"\bopen ai\b", "OpenAI"),
    (r"\bchat ?-?gpt\b", "ChatGPT"),
    (r"\bpy ?-?torch\b", "PyTorch"),
    (r"\bguard ?-?rails\b", "guardrails"),
    (r"\b(?:rear anchor|re ?-?ranker)(s?)\b", r"reranker\1"),
    (r"\bl\.? ?l\.? ?m\.?(s?)\b", r"LLM\1"),
    (r"\brag\b(?= (?:pipeline|system|setup|application|app|based|architecture|model)s?\b)", "RAG"),
)]
WORDS = re.compile(r"[a-z0-9']+")


def tidy(text):
    for pattern, repl in FIXES:
        text = pattern.sub(repl, text)
    text = " ".join(text.split())
    return text[:1].upper() + text[1:]

# PortAudio is not thread-safe: simultaneous calls crash the whole process.
# Every device operation therefore runs on this one thread.
PORTAUDIO = concurrent.futures.ThreadPoolExecutor(max_workers=1)


def list_devices():
    return PORTAUDIO.submit(_list_devices).result()


def _list_devices():
    """Return (mics, speakers). Speakers are WASAPI loopback devices."""
    p = pyaudio.PyAudio()
    try:
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        mics, loops = [], []
        for i in range(p.get_device_count()):
            d = p.get_device_info_by_index(i)
            if d["hostApi"] != wasapi["index"] or d["maxInputChannels"] < 1:
                continue
            entry = {"index": d["index"], "name": d["name"]}
            if d.get("isLoopbackDevice"):
                loops.append(entry)
            else:
                mics.append(entry)
        default_mic = wasapi.get("defaultInputDevice", -1)
        mics.sort(key=lambda m: m["index"] != default_mic)
        try:
            default_loop = p.get_default_wasapi_loopback()["index"]
            loops.sort(key=lambda m: m["index"] != default_loop)
        except (OSError, LookupError):
            pass
        return mics, loops
    finally:
        p.terminate()


def to_16k_mono(data, channels, rate):
    x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        x = x[: len(x) // channels * channels].reshape(-1, channels).mean(axis=1)
    if rate == RATE or len(x) == 0:
        return x
    if rate > RATE:
        # Windowed-sinc low-pass before downsampling, to avoid aliasing.
        n = np.arange(-24, 25)
        cutoff = 0.45 * RATE / rate
        h = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(len(n))
        x = np.convolve(x, h / h.sum(), mode="same")
    out_len = int(round(len(x) * RATE / rate))
    return np.interp(
        np.linspace(0, len(x), out_len, endpoint=False), np.arange(len(x)), x
    ).astype(np.float32)


class Vad:
    """Silero speech detector (bundled with faster-whisper). Unlike a loudness threshold it
    hears quiet speech in a noisy room and ignores fans, typing and music."""

    session = None

    def __init__(self):
        if Vad.session is None:
            import onnxruntime
            from faster_whisper.utils import get_assets_path

            opts = onnxruntime.SessionOptions()
            opts.intra_op_num_threads = opts.inter_op_num_threads = 1
            Vad.session = onnxruntime.InferenceSession(
                f"{get_assets_path()}/silero_vad_v6.onnx", opts, providers=["CPUExecutionProvider"])
        self.h = self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.context = np.zeros(64, dtype=np.float32)
        self.rest = np.zeros(0, dtype=np.float32)
        self.last = 0.0

    def __call__(self, x):
        """Highest speech probability (0-1) in this piece of 16 kHz audio."""
        x = np.concatenate([self.rest, x]).astype(np.float32, copy=False)
        n = len(x) // 512
        self.rest = x[n * 512:]
        if n:
            windows = x[: n * 512].reshape(n, 512)
            context = np.concatenate([self.context[None], windows[:-1, -64:]])
            probs, self.h, self.c = self.session.run(
                None, {"input": np.concatenate([context, windows], axis=1), "h": self.h, "c": self.c})
            self.context = windows[-1, -64:]
            self.last = float(probs.max())
        return self.last


class Segmenter:
    """Cuts a continuous stream into utterances at pauses."""

    SILENCE_END = 0.8   # pause that ends an utterance (seconds)
    LONG, SHORT_PAUSE = 5.0, 0.3  # after LONG seconds, a short pause is enough to cut
    MAX_LEN = 8.0       # force a cut during long monologues
    MIN_VOICED = 0.3
    START, KEEP = 0.5, 0.35  # speech probability that starts / continues an utterance
    PREROLL = 5         # 100 ms chunks kept from before speech was detected

    def __init__(self, speaker, emit):
        self.speaker = speaker
        self.emit = emit
        self.vad = Vad()
        self.preroll = collections.deque(maxlen=self.PREROLL)
        self._reset()

    def _reset(self):
        self.chunks = []
        self.voiced = 0.0
        self.silence = 0.0
        self.length = 0.0
        self.started = None

    def feed(self, x):
        dur = len(x) / RATE
        loud = self.vad(x) > (self.START if self.started is None else self.KEEP)
        if self.started is None:
            if not loud:
                self.preroll.append(x)
                return
            self.started = time.time()
            self.chunks = list(self.preroll)
            self.preroll.clear()
        self.chunks.append(x)
        self.length += dur
        if loud:
            self.voiced += dur
            self.silence = 0.0
        else:
            self.silence += dur
        pause = self.SILENCE_END if self.length < self.LONG else self.SHORT_PAUSE
        if self.silence >= pause or self.length >= self.MAX_LEN:
            self.flush()

    def flush(self, forced=False):
        if forced and self.voiced < self.MIN_VOICED:
            return  # speech has only just begun; keep collecting it
        if self.started is not None and self.voiced >= self.MIN_VOICED:
            self.emit(self.speaker, self.started, np.concatenate(self.chunks))
        self._reset()


class Source(threading.Thread):
    """One capture device feeding one Segmenter."""

    def __init__(self, pa, device_index, speaker, emit):
        super().__init__(daemon=True)
        info = pa.get_device_info_by_index(device_index)
        self.channels = max(1, int(info["maxInputChannels"]))
        self.rate = int(info["defaultSampleRate"])
        self.raw = queue.Queue()
        self.stopping = threading.Event()
        self.flush_request = threading.Event()
        self.segmenter = Segmenter(speaker, emit)
        self.stream = pa.open(
            format=pyaudio.paInt16,
            channels=self.channels,
            rate=self.rate,
            input=True,
            input_device_index=device_index,
            frames_per_buffer=int(self.rate * 0.1),
            stream_callback=self._callback,
        )

    def _callback(self, data, frames, time_info, status):
        self.raw.put(data)
        return (None, pyaudio.paContinue)

    def run(self):
        last = time.time()
        while not self.stopping.is_set():
            try:
                data = self.raw.get(timeout=0.1)
                self.segmenter.feed(to_16k_mono(data, self.channels, self.rate))
                last = time.time()
            except queue.Empty:
                # Loopback devices send nothing at all while the PC is silent.
                if time.time() - last > Segmenter.SILENCE_END:
                    self.segmenter.flush()
            if self.flush_request.is_set() and self.raw.empty():
                self.segmenter.flush(forced=True)
                self.flush_request.clear()
        self.segmenter.flush()

    def close(self):
        self.stopping.set()
        self.join(timeout=2)
        try:
            self.stream.stop_stream()
            self.stream.close()
        except OSError:
            pass


def merge_jobs(jobs, limit=28.0):
    """Join waiting clips per speaker: a few long clips are faster and better than many short ones."""
    merged = []
    gap = np.zeros(int(RATE * 0.3), dtype=np.float32)
    # "Them" first: the question matters more than my own words.
    for speaker, started, audio in sorted(jobs, key=lambda j: (j[0] != "Them", j[1])):
        if merged and merged[-1][0] == speaker and len(merged[-1][2]) + len(audio) <= limit * RATE:
            merged[-1] = (speaker, merged[-1][1], np.concatenate([merged[-1][2], gap, audio]))
        else:
            merged.append((speaker, started, audio))
    return merged


class Transcriber:
    def __init__(self, model_name, language, on_line, on_status):
        self.model_name = model_name
        self.language = language or None
        self.on_line = on_line
        self.on_status = on_status
        self.jobs = queue.Queue()
        self.ready = threading.Event()
        self.recent = collections.deque(maxlen=8)  # their lines: (started, ended, text)
        self.held = []  # my lines that may be the mic re-hearing theirs: (started, ended, text)
        self.pa = None
        self.sources = []
        threading.Thread(target=self._worker, daemon=True).start()

    @property
    def listening(self):
        return bool(self.sources)

    def start(self, mic_name, speaker_name):
        PORTAUDIO.submit(self._start, mic_name, speaker_name).result()

    def stop(self):
        PORTAUDIO.submit(self._stop).result()

    def _start(self, mic_name, speaker_name):
        self._stop()
        # Look devices up by name now: their numbers shift when a headset is plugged in.
        mics, loops = _list_devices()
        wanted = []
        for name, found, speaker in ((speaker_name, loops, "Them"), (mic_name, mics, "Me")):
            if name:
                match = next((d for d in found if d["name"] == name), None)
                if match is None:
                    raise ValueError(f"Audio device not found: {name}. Pick another.")
                wanted.append((match["index"], speaker))
        self.pa = pyaudio.PyAudio()
        try:
            for index, speaker in wanted:
                self.sources.append(Source(self.pa, index, speaker, self._enqueue))
            if not self.sources:
                raise ValueError("Pick at least one audio device.")
            for s in self.sources:
                s.start()
        except Exception:
            self._stop()
            raise

    def _stop(self):
        for s in self.sources:
            if s.ident is not None:
                s.close()
        self.sources = []
        if self.pa:
            self.pa.terminate()
            self.pa = None

    def catch_up(self, timeout=2.5):
        """Transcribe whatever is being said right now, before answering."""
        sources = list(self.sources)
        for s in sources:
            s.flush_request.set()
        end = time.time() + timeout
        while time.time() < end:
            if not any(s.flush_request.is_set() for s in sources):
                if self.jobs.unfinished_tasks == 0:
                    return
            time.sleep(0.05)

    def _enqueue(self, speaker, started, audio):
        self.jobs.put((speaker, started, audio))

    def _load(self):
        """Returns a function: 16 kHz audio -> text."""
        if self.model_name == "parakeet":
            import onnx_asr

            model = onnx_asr.load_model(PARAKEET, quantization="int8")
            # Audio cut mid-word can make it repeat itself ("the use of the use of..."); a
            # moment of silence at the end prevents that.
            pad = np.zeros(RATE // 2, dtype=np.float32)
            return lambda audio: model.recognize(np.concatenate([audio, pad]), sample_rate=RATE)
        from faster_whisper import WhisperModel

        model = WhisperModel(self.model_name, device="cpu", compute_type="int8", cpu_threads=6)

        def recognize(audio):
            segments, _ = model.transcribe(
                audio,
                language=self.language,
                beam_size=1,
                vad_filter=True,
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            return " ".join(
                s.text.strip() for s in segments
                if not (s.no_speech_prob > 0.6 and s.avg_logprob < -0.8)
            )
        return recognize

    def _worker(self):
        try:
            self.on_status(f"Loading speech model '{self.model_name}' (first run downloads it)...")
            recognize = self._load()
            # The first run of a model is slow; get it over with before the meeting.
            recognize(np.zeros(RATE, dtype=np.float32))
        except Exception as e:
            self.on_status(f"Speech model failed to load: {e}")
            return
        self.ready.set()
        self.on_status("Speech model ready.")
        behind = False
        while True:
            try:
                waiting = [self.jobs.get(timeout=0.2 if self.held else None)]
            except queue.Empty:
                waiting = []
            while not self.jobs.empty():
                waiting.append(self.jobs.get())
            try:
                if len(waiting) > 6:
                    behind = True
                    self.on_status("Catching up on transcription...")
                for speaker, started, audio in merge_jobs(waiting):
                    self._transcribe(recognize, speaker, started, audio)
                self._release()
                if behind and self.jobs.empty():
                    behind = False
                    self.on_status("Listening.")
            except Exception as e:
                self.on_status(f"Transcription error: {e}")
            finally:
                for _ in waiting:
                    self.jobs.task_done()

    def _transcribe(self, recognize, speaker, started, audio):
        text = tidy(recognize(audio))
        if not WORDS.search(text.lower()):
            return
        ended = started + len(audio) / RATE
        if speaker == "Me":
            self.held.append((started, ended, text))
        else:
            self.recent.append((started, ended, text))
            self.on_line(speaker, started, text)

    def _release(self):
        """Show my lines once their words can be compared with what they said at the same time."""
        for line in list(self.held):
            started, ended, text = line
            if self._is_echo(started, ended, text):
                self.held.remove(line)
            elif not self._them_pending(ended) or time.time() - ended > 10:
                self.held.remove(line)
                self.on_line("Me", started, text)

    def _them_pending(self, before):
        """Is there speech from them, begun before `before`, that is not transcribed yet?"""
        with self.jobs.mutex:
            if any(j[0] == "Them" and j[1] < before for j in self.jobs.queue):
                return True
        return any(
            s.segmenter.speaker == "Them" and (s.segmenter.started or before) < before
            for s in self.sources
        )

    def _is_echo(self, started, ended, text):
        """Without headphones the mic re-hears the speakers: drop my line if most of its words,
        in order, are in what they were saying at that moment, or if it is a few words
        begun while they were still talking (usually a garbled echo)."""
        mine = WORDS.findall(text.lower())
        overlapping = [(s, e, t) for s, e, t in self.recent if s < ended + 1 and e > started - 1]
        if len(mine) <= 3 and any(
            s <= started < e - Segmenter.SILENCE_END for s, e, t in overlapping
        ):
            return True
        theirs = WORDS.findall(" ".join(t for s, e, t in overlapping).lower())
        if not mine or not theirs:
            return False
        blocks = difflib.SequenceMatcher(None, mine, theirs, autojunk=False).get_matching_blocks()
        return sum(b.size for b in blocks) >= 0.5 * len(mine)
