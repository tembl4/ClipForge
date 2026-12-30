from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from app.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class WordTimestamp:
    word: str
    start: float
    end: float
    probability: float = 1.0


@dataclass(slots=True)
class TranscriptSegment:
    start: float
    end: float
    text: str
    words: list[WordTimestamp] = field(default_factory=list)


@dataclass(slots=True)
class TranscriptResult:
    language: str
    duration_sec: float
    segments: list[TranscriptSegment]
    words: list[WordTimestamp]

    def format_dialog(self, start_sec: float = 0.0, end_sec: Optional[float] = None) -> str:
        lines: list[str] = []
        for seg in self.segments:
            if seg.end < start_sec:
                continue
            if end_sec is not None and seg.start > end_sec:
                continue
            mm = int(seg.start // 60)
            ss = int(seg.start % 60)
            lines.append(f"[{mm:02d}:{ss:02d}] {seg.text.strip()}")
        return "\n".join(lines)

    def extract_words_in_range(
        self,
        start_sec: float,
        end_sec: float,
        *,
        rebase_to_zero: bool = True,
    ) -> list[dict[str, Any]]:
        tokens: list[dict[str, Any]] = []
        for w in self.words:
            if w.end < start_sec or w.start > end_sec:
                continue
            w_start = max(0.0, w.start - start_sec) if rebase_to_zero else w.start
            w_end = max(w_start + 0.05, w.end - start_sec) if rebase_to_zero else w.end
            if rebase_to_zero and w_start > (end_sec - start_sec):
                continue
            tokens.append(
                {
                    "word": w.word.strip(),
                    "start": round(w_start, 3),
                    "end": round(w_end, 3),
                }
            )
        return tokens


def resolve_whisper_device_and_compute(
    requested_device: str = "auto",
    requested_compute: str = "auto",
) -> tuple[str, str]:
    """Автоматически определяет GPU (CUDA float16) или CPU (int8) без падения при отсутствии Torch."""
    device = (requested_device or "auto").lower()
    compute = (requested_compute or "auto").lower()

    if device == "auto":
        cuda_available = False
        try:
            import ctranslate2

            cuda_available = ctranslate2.get_cuda_device_count() > 0
        except Exception:
            try:
                import torch

                cuda_available = bool(torch.cuda.is_available())
            except Exception:
                cuda_available = False
        device = "cuda" if cuda_available else "cpu"

    if compute == "auto":
        compute = "float16" if device == "cuda" else "int8"

    return device, compute


class SpeechTranscriber:
    """
    Потокобезопасная обертка над Faster-Whisper с пословными таймкодами,
    поддержкой русского и английского языков и ленивой загрузкой модели.
    """

    def __init__(self) -> None:
        self._model_lock = asyncio.Lock()
        self._inference_lock = asyncio.Lock()
        self._cached_key: Optional[tuple[str, str, str]] = None
        self._model: Any = None

    async def _get_model(self, model_name: str, device: str, compute_type: str) -> Any:
        key = (model_name, device, compute_type)
        async with self._model_lock:
            if self._model is not None and self._cached_key == key:
                return self._model

            def _load() -> Any:
                from faster_whisper import WhisperModel

                logger.info(
                    "Загрузка Faster-Whisper: model=%s, device=%s, compute=%s",
                    model_name,
                    device,
                    compute_type,
                )
                return WhisperModel(model_name, device=device, compute_type=compute_type)

            self._model = await asyncio.to_thread(_load)
            self._cached_key = key
            return self._model

    async def transcribe(
        self,
        audio_path: Path,
        *,
        model_name: Optional[str] = None,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        language: Optional[str] = None,
        time_offset_sec: float = 0.0,
    ) -> TranscriptResult:
        if not audio_path.exists():
            raise FileNotFoundError(f"Файл для транскрибации не найден: {audio_path}")

        cfg = get_settings()
        target_model = model_name or cfg.whisper_model
        resolved_device, resolved_compute = resolve_whisper_device_and_compute(
            device or cfg.whisper_device,
            compute_type or cfg.whisper_compute_type,
        )

        whisper = await self._get_model(target_model, resolved_device, resolved_compute)

        def _run_transcribe() -> TranscriptResult:
            segments_iter, info = whisper.transcribe(
                str(audio_path),
                language=language,  # None => автоопределение RU/EN и др.
                beam_size=5,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
                word_timestamps=True,
                condition_on_previous_text=True,
            )

            segments: list[TranscriptSegment] = []
            all_words: list[WordTimestamp] = []

            for raw_seg in segments_iter:
                seg_words: list[WordTimestamp] = []
                if raw_seg.words:
                    for w in raw_seg.words:
                        text_w = (w.word or "").strip()
                        if not text_w:
                            continue
                        wt = WordTimestamp(
                            word=text_w,
                            start=round(float(w.start) + time_offset_sec, 3),
                            end=round(float(w.end) + time_offset_sec, 3),
                            probability=float(getattr(w, "probability", 1.0)),
                        )
                        seg_words.append(wt)
                        all_words.append(wt)

                seg_text = (raw_seg.text or "").strip()
                if not seg_text:
                    continue

                segments.append(
                    TranscriptSegment(
                        start=round(float(raw_seg.start) + time_offset_sec, 3),
                        end=round(float(raw_seg.end) + time_offset_sec, 3),
                        text=seg_text,
                        words=seg_words,
                    )
                )

            return TranscriptResult(
                language=getattr(info, "language", language or "ru"),
                duration_sec=float(getattr(info, "duration", 0.0)),
                segments=segments,
                words=all_words,
            )

        async with self._inference_lock:
            return await asyncio.to_thread(_run_transcribe)
