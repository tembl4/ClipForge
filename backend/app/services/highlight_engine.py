from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from app.db.models import ClipCategory
from app.services.audio_dynamics import AudioProfile
from app.services.chat_monitor import ChatAnalyzer, ChatMessage
from app.services.llm_evaluator import LLMCandidateMoment, LLMConfig, LLMEvaluator
from app.services.transcriber import TranscriptResult, WordTimestamp

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class HighlightConfig:
    min_ai_score: int = 65
    min_clip_duration_sec: int = 20
    max_clip_duration_sec: int = 90
    context_pre_roll_sec: float = 4.0
    preferred_categories: list[str] = field(
        default_factory=lambda: ["debate", "situation", "humor", "highlight"]
    )
    category_weights: dict[str, float] = field(
        default_factory=lambda: {"debate": 1.15, "situation": 1.10, "humor": 1.0, "highlight": 1.0}
    )
    window_size_sec: float = 110.0
    window_stride_sec: float = 80.0


@dataclass(slots=True)
class ScoredHighlight:
    start_sec: float
    end_sec: float
    duration_sec: float
    category: ClipCategory
    title: str
    reason: str
    ai_score: int
    llm_score: int
    chat_score: int
    audio_score: int
    peak_chat_rate: float
    peak_audio_rms: float
    transcript_excerpt: str
    words_rebased: list[dict[str, Any]]


class HighlightEngine:
    """
    Движок умного поиска моментов (AI Highlight Engine):
    - скользящие окна по речи с перекрытием контекста;
    - мультимодальный скоринг (LLM смысл + чат + аудиодинамика);
    - Smart Clipping: выравнивание границ по паузам речи + предконтекст 3–5 сек;
    - дедупликация и объединение соседних/перекрывающихся моментов.
    """

    def __init__(self, llm_evaluator: Optional[LLMEvaluator] = None) -> None:
        self.llm = llm_evaluator or LLMEvaluator()

    async def find_highlights(
        self,
        *,
        streamer_name: str,
        transcript: TranscriptResult,
        audio_profile: AudioProfile,
        chat_messages: list[ChatMessage],
        llm_config: LLMConfig,
        highlight_cfg: HighlightConfig,
        timeline_start_sec: float,
        timeline_end_sec: float,
        audio_offset_sec: float = 0.0,
    ) -> list[ScoredHighlight]:
        """
        timeline_start_sec / timeline_end_sec заданы в координатах источника (VOD или Live-сессии).
        audio_offset_sec — смещение начала локального аудиофайла относительно источника (для VOD с range_start).
        """
        if timeline_end_sec <= timeline_start_sec + 5.0:
            return []

        baseline_chat_rate = ChatAnalyzer.compute_baseline_rate(
            chat_messages,
            range_start=timeline_start_sec,
            range_end=timeline_end_sec,
        )
        has_chat_data = len(chat_messages) >= 3

        windows = self._build_sliding_windows(
            timeline_start_sec,
            timeline_end_sec,
            window_size=highlight_cfg.window_size_sec,
            stride=highlight_cfg.window_stride_sec,
        )

        raw_candidates: list[ScoredHighlight] = []

        for w_start, w_end in windows:
            dialog_text = self._format_window_transcript(transcript, w_start, w_end)
            chat_win = ChatAnalyzer.score_window(
                chat_messages,
                w_start,
                w_end,
                baseline_rate=baseline_chat_rate,
            )
            audio_score_win, peak_rms_win = audio_profile.score_window(
                max(0.0, w_start - audio_offset_sec),
                max(0.0, w_end - audio_offset_sec),
            )

            # Пропускаем абсолютно пустые интервалы без речи и без активности чата
            if len(dialog_text.strip()) < 20 and chat_win.chat_score < 35:
                continue

            chat_summary = (
                f"сообщений={chat_win.message_count}, пик={chat_win.peak_msg_rate:.2f} msg/s "
                f"(фон {chat_win.baseline_msg_rate:.2f} msg/s), юмор={chat_win.humor_hits}, "
                f"хайп={chat_win.hype_hits}, споры={chat_win.debate_hits}. "
                f"Примеры: {' | '.join(chat_win.sample_messages[:5])}"
                if chat_win.message_count > 0
                else "данные чата отсутствуют"
            )
            audio_summary = (
                f"пик громкости {peak_rms_win:.1f} dBFS (медиана {audio_profile.median_rms_db:.1f} dBFS), "
                f"оценка динамики {audio_score_win}/100"
            )

            llm_moments = await self.llm.evaluate_window(
                llm_config,
                streamer_name=streamer_name,
                window_start_sec=w_start,
                window_end_sec=w_end,
                transcript_text=dialog_text or "[Речь не распознана]",
                chat_summary=chat_summary,
                audio_summary=audio_summary,
                preferred_categories=highlight_cfg.preferred_categories,
            )

            for cand in llm_moments:
                scored = self._score_and_align_candidate(
                    cand=cand,
                    transcript=transcript,
                    audio_profile=audio_profile,
                    chat_messages=chat_messages,
                    baseline_chat_rate=baseline_chat_rate,
                    has_chat_data=has_chat_data,
                    highlight_cfg=highlight_cfg,
                    timeline_start_sec=timeline_start_sec,
                    timeline_end_sec=timeline_end_sec,
                    audio_offset_sec=audio_offset_sec,
                )
                if scored is not None:
                    raw_candidates.append(scored)

        deduped = self.deduplicate_and_merge(
            raw_candidates,
            max_clip_duration=float(highlight_cfg.max_clip_duration_sec),
            transcript=transcript,
        )
        # Фильтруем по минимальному порогу ИИ и приоритетным категориям
        allowed = set(highlight_cfg.preferred_categories or [])
        survivors = [
            item
            for item in deduped
            if item.ai_score >= highlight_cfg.min_ai_score
            and (not allowed or item.category.value in allowed)
        ]
        survivors.sort(key=lambda c: (-c.ai_score, c.start_sec))
        return survivors

    @staticmethod
    def _build_sliding_windows(
        start_sec: float,
        end_sec: float,
        *,
        window_size: float,
        stride: float,
    ) -> list[tuple[float, float]]:
        total = end_sec - start_sec
        if total <= window_size:
            return [(start_sec, end_sec)]

        windows: list[tuple[float, float]] = []
        cursor = start_sec
        while cursor < end_sec:
            w_end = min(end_sec, cursor + window_size)
            windows.append((cursor, w_end))
            if w_end >= end_sec:
                break
            cursor += stride
            # Если хвост слишком короткий (< 25с), расширяем предыдущее окно в конец
            if end_sec - cursor < 25.0:
                windows[-1] = (windows[-1][0], end_sec)
                break
        return windows

    @staticmethod
    def _format_window_transcript(
        transcript: TranscriptResult,
        start_sec: float,
        end_sec: float,
    ) -> str:
        lines: list[str] = []
        for seg in transcript.segments:
            if seg.end < start_sec or seg.start > end_sec:
                continue
            lines.append(f"[{seg.start:.1f}s - {seg.end:.1f}s] {seg.text.strip()}")
        return "\n".join(lines)

    def _score_and_align_candidate(
        self,
        *,
        cand: LLMCandidateMoment,
        transcript: TranscriptResult,
        audio_profile: AudioProfile,
        chat_messages: list[ChatMessage],
        baseline_chat_rate: float,
        has_chat_data: bool,
        highlight_cfg: HighlightConfig,
        timeline_start_sec: float,
        timeline_end_sec: float,
        audio_offset_sec: float,
    ) -> Optional[ScoredHighlight]:
        # 1. Smart Clipping — выравнивание границ по паузам речи (никогда не режем на полуслове)
        start_sec, end_sec = self.snap_boundaries_to_pauses(
            raw_start=cand.start_sec,
            raw_end=cand.end_sec,
            words=transcript.words,
            audio_profile=audio_profile,
            pre_roll_sec=highlight_cfg.context_pre_roll_sec,
            min_duration=float(highlight_cfg.min_clip_duration_sec),
            max_duration=float(highlight_cfg.max_clip_duration_sec),
            bounds_min=timeline_start_sec,
            bounds_max=timeline_end_sec,
            audio_offset_sec=audio_offset_sec,
        )
        duration = round(end_sec - start_sec, 2)
        if duration < 5.0:
            return None

        # 2. Точный мультимодальный пересчет оценок на выровненном интервале
        chat_metrics = ChatAnalyzer.score_window(
            chat_messages,
            start_sec,
            end_sec,
            baseline_rate=baseline_chat_rate,
        )
        audio_score, peak_rms = audio_profile.score_window(
            max(0.0, start_sec - audio_offset_sec),
            max(0.0, end_sec - audio_offset_sec),
        )

        if has_chat_data:
            raw_combined = (
                cand.llm_score * 0.62
                + chat_metrics.chat_score * 0.23
                + audio_score * 0.15
            )
        else:
            # Если чат недоступен (отключен у канала), не занижаем оценку искусственно
            raw_combined = cand.llm_score * 0.80 + audio_score * 0.20

        cat_weight = float(highlight_cfg.category_weights.get(cand.category.value, 1.0))
        final_score = int(round(max(0.0, min(100.0, raw_combined * cat_weight))))

        excerpt = transcript.format_dialog(start_sec, end_sec)
        words_rebased = transcript.extract_words_in_range(start_sec, end_sec, rebase_to_zero=True)

        return ScoredHighlight(
            start_sec=round(start_sec, 2),
            end_sec=round(end_sec, 2),
            duration_sec=duration,
            category=cand.category,
            title=cand.title,
            reason=cand.reason,
            ai_score=final_score,
            llm_score=cand.llm_score,
            chat_score=chat_metrics.chat_score,
            audio_score=audio_score,
            peak_chat_rate=chat_metrics.peak_msg_rate,
            peak_audio_rms=peak_rms,
            transcript_excerpt=excerpt,
            words_rebased=words_rebased,
        )

    @staticmethod
    def snap_boundaries_to_pauses(
        *,
        raw_start: float,
        raw_end: float,
        words: list[WordTimestamp],
        audio_profile: AudioProfile,
        pre_roll_sec: float,
        min_duration: float,
        max_duration: float,
        bounds_min: float,
        bounds_max: float,
        audio_offset_sec: float = 0.0,
    ) -> tuple[float, float]:
        """
        Выравнивает начало и конец клипа по естественным паузам между словами/фразами,
        захватывая предконтекст (3–5 сек) и удерживая длину в [min_duration, max_duration].
        """
        # Вычисляем паузы между последовательными словами (>= 0.32s)
        pause_points: list[tuple[float, float]] = []  # (midpoint_sec, gap_duration)
        if words:
            pause_points.append((max(bounds_min, words[0].start - 0.35), 0.6))
            for idx in range(1, len(words)):
                gap = words[idx].start - words[idx - 1].end
                if gap >= 0.32:
                    mid = words[idx - 1].end + min(0.25, gap * 0.5)
                    pause_points.append((mid, gap))
            pause_points.append((min(bounds_max, words[-1].end + 0.45), 0.8))

        desired_start = max(bounds_min, raw_start - pre_roll_sec)
        snapped_start = desired_start

        start_candidates = [
            (pt, gap)
            for pt, gap in pause_points
            if desired_start - 4.5 <= pt <= raw_start + 1.0 and pt >= bounds_min
        ]
        if start_candidates:
            # Выбираем паузу ближайшую к desired_start, с бонусом за большую длительность паузы
            snapped_start = min(
                start_candidates,
                key=lambda item: abs(item[0] - desired_start) - min(1.5, item[1]) * 0.8,
            )[0]
        elif audio_profile.sub_bins_100ms_db:
            rel_quiet = audio_profile.find_quietest_pause(
                max(0.0, desired_start - audio_offset_sec),
                search_before=2.5,
                search_after=2.0,
            )
            snapped_start = max(bounds_min, rel_quiet + audio_offset_sec)

        # Конец: даем ~1.2с на завершение реакции/фразы и ищем паузу впереди
        desired_end = min(bounds_max, raw_end + 1.2)
        snapped_end = desired_end
        end_candidates = [
            (pt, gap)
            for pt, gap in pause_points
            if raw_end - 2.0 <= pt <= desired_end + 5.5 and pt <= bounds_max
        ]
        if end_candidates:
            snapped_end = min(
                end_candidates,
                key=lambda item: abs(item[0] - desired_end) - min(1.5, item[1]) * 0.8,
            )[0]
        elif audio_profile.sub_bins_100ms_db:
            rel_quiet = audio_profile.find_quietest_pause(
                max(0.0, desired_end - audio_offset_sec),
                search_before=1.5,
                search_after=3.0,
            )
            snapped_end = min(bounds_max, rel_quiet + audio_offset_sec)

        # Проверка минимальной и максимальной длительности с сохранением целых слов
        cur_dur = snapped_end - snapped_start
        if cur_dur < min_duration:
            deficit = min_duration - cur_dur
            expand_left = min(deficit * 0.55, snapped_start - bounds_min)
            snapped_start -= expand_left
            remaining_deficit = min_duration - (snapped_end - snapped_start)
            if remaining_deficit > 0:
                snapped_end = min(bounds_max, snapped_end + remaining_deficit)
            # Если уперлись в bounds_max, добираем влево
            if (snapped_end - snapped_start) < min_duration:
                snapped_start = max(bounds_min, snapped_end - min_duration)

            # Перепривязываем расширенные границы к паузам, если они рядом
            if words:
                for pt, _ in pause_points:
                    if abs(pt - snapped_start) <= 1.5 and (snapped_end - pt) >= min_duration * 0.9:
                        snapped_start = pt
                        break

        if (snapped_end - snapped_start) > max_duration:
            limit_end = snapped_start + max_duration
            fit_ends = [
                pt for pt, _ in pause_points if snapped_start + min_duration <= pt <= limit_end
            ]
            snapped_end = max(fit_ends) if fit_ends else limit_end

        snapped_start = max(bounds_min, snapped_start)
        snapped_end = min(bounds_max, max(snapped_start + 3.0, snapped_end))
        return round(snapped_start, 2), round(snapped_end, 2)

    @staticmethod
    def deduplicate_and_merge(
        candidates: list[ScoredHighlight],
        *,
        max_clip_duration: float,
        transcript: TranscriptResult,
    ) -> list[ScoredHighlight]:
        """Объединяет перекрывающиеся или сработавшие подряд триггеры в один связный клип."""
        if len(candidates) <= 1:
            return candidates

        ordered = sorted(candidates, key=lambda c: (c.start_sec, -c.ai_score))
        merged: list[ScoredHighlight] = []

        for cur in ordered:
            if not merged:
                merged.append(cur)
                continue

            prev = merged[-1]
            overlap = min(prev.end_sec, cur.end_sec) - max(prev.start_sec, cur.start_sec)
            gap = cur.start_sec - prev.end_sec
            min_len = max(1.0, min(prev.duration_sec, cur.duration_sec))
            combined_span = max(prev.end_sec, cur.end_sec) - min(prev.start_sec, cur.start_sec)

            is_overlapping = overlap > 0 and (overlap / min_len) >= 0.25
            is_adjacent = 0 <= gap <= 6.0

            if (is_overlapping or is_adjacent) and combined_span <= max_clip_duration:
                best = prev if prev.ai_score >= cur.ai_score else cur
                new_start = round(min(prev.start_sec, cur.start_sec), 2)
                new_end = round(max(prev.end_sec, cur.end_sec), 2)
                combined_reason = best.reason
                if cur.reason and cur.reason not in prev.reason and prev.reason not in cur.reason:
                    combined_reason = f"{prev.reason} {cur.reason}".strip()[:500]

                merged[-1] = ScoredHighlight(
                    start_sec=new_start,
                    end_sec=new_end,
                    duration_sec=round(new_end - new_start, 2),
                    category=best.category,
                    title=best.title,
                    reason=combined_reason,
                    ai_score=max(prev.ai_score, cur.ai_score),
                    llm_score=max(prev.llm_score, cur.llm_score),
                    chat_score=max(prev.chat_score, cur.chat_score),
                    audio_score=max(prev.audio_score, cur.audio_score),
                    peak_chat_rate=max(prev.peak_chat_rate, cur.peak_chat_rate),
                    peak_audio_rms=max(prev.peak_audio_rms, cur.peak_audio_rms),
                    transcript_excerpt=transcript.format_dialog(new_start, new_end),
                    words_rebased=transcript.extract_words_in_range(
                        new_start, new_end, rebase_to_zero=True
                    ),
                )
            elif is_overlapping and (overlap / min_len) >= 0.45:
                # Сильное перекрытие, но объединение превышает max_clip_duration -> оставляем лучший
                if cur.ai_score > prev.ai_score:
                    merged[-1] = cur
            else:
                merged.append(cur)

        return merged
