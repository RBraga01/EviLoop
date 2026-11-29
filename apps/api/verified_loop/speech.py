"""Optional transcription on the work server. Audio and draft text stay in memory."""
import json
from pathlib import Path
from threading import BoundedSemaphore

SAMPLE_RATE = 16_000
MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * 15


class SpeechBusy(Exception):
    pass


class SpeechRecognizer:
    def __init__(self, model_path: Path):
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError:
            raise RuntimeError("Install requirements-voice.txt to enable transcription") from None

        if not model_path.is_dir():
            raise RuntimeError("EVILOOP_STT_MODEL must be a downloaded Vosk model directory")
        SetLogLevel(-1)
        self.model = Model(model_path=str(model_path))
        self.recognizer = KaldiRecognizer
        self.slot = BoundedSemaphore(1)

    def transcribe(self, audio: bytes) -> str:
        if not self.slot.acquire(blocking=False):
            raise SpeechBusy()
        try:
            recognizer = self.recognizer(self.model, SAMPLE_RATE)
            parts = []
            for start in range(0, len(audio), 8000):
                if recognizer.AcceptWaveform(audio[start:start + 8000]):
                    parts.append(json.loads(recognizer.Result())["text"])
            parts.append(json.loads(recognizer.FinalResult())["text"])
            return " ".join(part for part in parts if part)
        finally:
            self.slot.release()
