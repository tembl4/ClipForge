from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from app.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AudioBin:
    sec_index: int
    rms_db: float
    peak_db: float
    burst_score: float
    is_quiet: bool


@dataclass(slots=True)
class AudioProfile:
    duration_sec: float
    median_rms_db: float
    bins_1s: list[AudioBin]
    sub_bins_100ms_db: list[float]  # Разрешение 0.1s для точного поиска пауз при обрезке

    def score_window(self, start_sec: float, end_sec: float) -> tuple[int, float]:
        """Возвращает (audio_score 0..100, peak_rms_db) для заданного временного окна."""
        if not self.bins_1s:
            return 0, -60.0

        s_idx = max(0, int(math.floor(start_sec)))
        e_idx = min(len(self.bins_1s) - 1, int(math.ceil(end_sec)))
        if e_idx < s_idx:
            return 0, -60.0

        window_bins = self.bins_1s[s_idx : e_idx + 1]
        if not window_bins:
            return 0, -60.0

        peak_rms = max(b.rms_db for b in window_bins)
        avg_rms = sum(b.rms_db for b in window_bins) / len(window_bins)
        max_burst = max(b.burst_score for b in window_bins)
        elevated_bins = sum(1 for b in window_bins if b.rms_db > self.median_rms_db + 4.5)

        # Динамический контраст (резкое повышение тона, смех, экспрессия относительно фона)
        contrast = max(0.0, peak_rms - self.median_rms_db)
        sustained_contrast = max(0.0, avg_rms - self.median_rms_db)

        contrast_pts = min(45.0, contrast * 3.8)
        burst_pts = min(30.0, max_burst * 2.5)
        sustained_pts = min(25.0, sustained_contrast * 3.2 + elevated_bins * 1.4)

        score = int(round(min(100.0, contrast_pts + burst_pts + sustained_pts)))
        return score, round(peak_rms, 2)

    def find_quietest_pause(
        self,
        target_sec: float,
        *,
        search_before: float = 2.5,
        search_after: float = 2.5,
    ) -> float:
        """Находит точку с минимальной энергией (естественную паузу) рядом с target_sec."""
        if not self.sub_bins_100ms_db:
            return target_sec

        min_idx = max(0, int(round((target_sec - search_before) * 10)))
        max_idx = min(len(self.sub_bins_100ms_db) - 1, int(round((target_sec + search_after) * 10)))
        if max_idx <= min_idx:
            return target_sec

        best_idx = min_idx
        best_db = self.sub_bins_100ms_db[min_idx]
        for idx in range(min_idx, max_idx + 1):
            # Небольшое предпочтение точкам ближе к target_sec при равной тишине
            dist_penalty = abs(idx / 10.0 - target_sec) * 0.4
            effective = self.sub_bins_100ms_db[idx] + dist_penalty
            if effective < best_db:
                best_db = effective
                best_idx = idx
        return round(best_idx / 10.0, 2)


class AudioDynamicsAnalyzer:
    """
    Вычисляет профиль громкости (RMS), резких перепадов интонации и пауз
    через FFmpeg PCM-декодирование и NumPy.
    """

    SAMPLE_RATE = 16000

    def __init__(self, ffmpeg_bin: Optional[str] = None) -> None:
        self._ffmpeg_bin = ffmpeg_bin or get_settings().ffmpeg_bin

    async def analyze_file(
        self,
        media_path: Path,
        *,
        start_offset_sec: float = 0.0,
        duration_sec: Optional[float] = None,
    ) -> AudioProfile:
        if not media_path.exists():
            raise FileNotFoundError(f"Аудиофайл не найден: {media_path}")

        cmd = [self._ffmpeg_bin, "-v", "error"]
        if start_offset_sec > 0:
            cmd.extend(["-ss", f"{start_offset_sec:.3f}"])
        cmd.extend(["-i", str(media_path)])
        if duration_sec is not None and duration_sec > 0:
            cmd.extend(["-t", f"{duration_sec:.3f}"])
        cmd.extend(
            [
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(self.SAMPLE_RATE),
                "-f",
                "s16le",
                "pipe:1",
            ]
        )

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        raw_pcm, stderr = await proc.communicate()
        if proc.returncode != 0 and not raw_pcm:
            err = stderr.decode("utf-8", errors="ignore").strip()
            logger.warning("AudioDynamics FFmpeg error for %s: %s", media_path.name, err)
            return AudioProfile(duration_sec=0.0, median_rms_db=-60.0, bins_1s=[], sub_bins_100ms_db=[])

        return await asyncio.to_thread(self._compute_profile_from_pcm, raw_pcm)

    def _compute_profile_from_pcm(self, raw_pcm: bytes) -> AudioProfile:
        usable_len = len(raw_pcm) - (len(raw_pcm) % 2)
        if usable_len < 3200:  # меньше 0.1с
            return AudioProfile(duration_sec=0.0, median_rms_db=-60.0, bins_1s=[], sub_bins_100ms_db=[])

        samples = np.frombuffer(raw_pcm[:usable_len], dtype=np.int16).astype(np.float32) / 32768.0
        total_duration = len(samples) / float(self.SAMPLE_RATE)

        # 100ms суб-бины для точного поиска пауз
        step_100ms = self.SAMPLE_RATE // 10
        n_sub = len(samples) // step_100ms
        sub_db: list[float] = []
        if n_sub > 0:
            trimmed = samples[: n_sub * step_100ms].reshape(n_sub, step_100ms)
            rms_100 = np.sqrt(np.mean(trimmed * trimmed, axis=1) + 1e-10)
            db_100 = 20.0 * np.log10(np.maximum(rms_100, 1e-5))
            sub_db = [round(float(x), 2) for x in db_100]

        # 1-секундные бины для анализа динамики
        step_1s = self.SAMPLE_RATE
        n_sec = max(1, int(math.ceil(len(samples) / step_1s)))
        bins_1s: list[AudioBin] = []
        rms_values: list[float] = []

        prev_rms_db: Optional[float] = None
        for sec in range(n_sec):
            chunk = samples[sec * step_1s : (sec + 1) * step_1s]
            if len(chunk) == 0:
                continue
            rms = float(np.sqrt(np.mean(chunk * chunk) + 1e-10))
            peak = float(np.max(np.abs(chunk)) + 1e-10)
            rms_db = 20.0 * math.log10(max(rms, 1e-5))
            peak_db = 20.0 * math.log10(max(peak, 1e-5))

            # Вычисляем быструю вариативность внутри секунды (смех/прерывистая экспрессия)
            burst = 0.0
            if prev_rms_db is not None:
                burst += max(0.0, rms_db - prev_rms_db)
            if len(chunk) >= step_100ms * 4:
                sub_chunks = chunk[: (len(chunk) // step_100ms) * step_100ms].reshape(-1, step_100ms)
                sub_rms = 20.0 * np.log10(np.maximum(np.sqrt(np.mean(sub_chunks * sub_chunks, axis=1)), 1e-5))
                burst += float(np.std(sub_rms)) * 0.6

            prev_rms_db = rms_db
            rms_values.append(rms_db)
            bins_1s.append(
                AudioBin(
                    sec_index=sec,
                    rms_db=round(rms_db, 2),
                    peak_db=round(peak_db, 2),
                    burst_score=round(burst, 2),
                    is_quiet=rms_db < -42.0,
                )
            )

        non_silent = [v for v in rms_values if v > -52.0]
        median_db = float(np.median(non_silent)) if non_silent else -40.0

        return AudioProfile(
            duration_sec=round(total_duration, 2),
            median_rms_db=round(median_db, 2),
            bins_1s=bins_1s,
            sub_bins_100ms_db=sub_db,
        )
