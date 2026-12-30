from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.db.models import ClipCategory, LLMProvider
from app.services.audio_dynamics import AudioDynamicsAnalyzer, AudioProfile
from app.services.chat_monitor import ChatAnalyzer, ChatMessage
from app.services.highlight_engine import HighlightConfig, HighlightEngine
from app.services.llm_evaluator import (
    LLMCandidateMoment,
    LLMConfig,
    LLMEvaluator,
    extract_json_object,
)
from app.services.storage import StorageManager
from app.services.transcriber import TranscriptResult, TranscriptSegment, WordTimestamp
from app.services.twitch_api import (
    parse_twitch_duration,
    parse_twitch_login,
    parse_twitch_vod_id,
)
from app.services.video_editor import VideoEditorService, build_ass_subtitles


def test_twitch_parsers() -> None:
    assert parse_twitch_login("https://www.twitch.tv/bratishkinoff") == "bratishkinoff"
    assert parse_twitch_login("@Evelone192") == "evelone192"
    assert parse_twitch_login("SilverName") == "silvername"
    assert parse_twitch_vod_id("https://www.twitch.tv/videos/2345678901?t=01h02m03s") == "2345678901"
    assert parse_twitch_duration("2h15m30s") == 8130.0
    assert parse_twitch_duration("45m10s") == 2710.0


def test_chat_spike_and_sentiment_scoring() -> None:
    messages: list[ChatMessage] = []
    # Фоновый поток 0..100с: по 1 сообщению раз в 2 секунды
    for t in range(0, 100, 2):
        messages.append(ChatMessage(timestamp_sec=float(t), username=f"u{t}", text="привет чат"))

    # Резкий спайк на 60..70с со спором и эмоутами
    for i in range(45):
        messages.append(
            ChatMessage(
                timestamp_sec=60.0 + (i % 10) * 0.8,
                username=f"viewer{i}",
                text="KEKW ОРУ БРЕД СПОР?!",
                emote_count=2,
            )
        )

    baseline = ChatAnalyzer.compute_baseline_rate(messages, 0.0, 100.0)
    quiet = ChatAnalyzer.score_window(messages, 5.0, 25.0, baseline_rate=baseline)
    spike = ChatAnalyzer.score_window(messages, 58.0, 72.0, baseline_rate=baseline)

    assert spike.chat_score > quiet.chat_score + 40
    assert spike.peak_msg_rate > quiet.peak_msg_rate
    assert spike.humor_hits > 0
    assert spike.debate_hits > 0


@pytest.mark.asyncio
async def test_audio_dynamics_detects_loud_burst_and_pause(tmp_path: Path) -> None:
    # 0..3с тихо (-40dB), 3..6с пауза/тишина, 6..9с громкий пик (0.8 amplitude)
    audio_path = tmp_path / "dyn.wav"
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=220:duration=3,volume=0.02",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=16000:cl=mono:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=660:duration=4,volume=0.8",
        "-filter_complex",
        "[0:a][1:a][2:a]concat=n=3:v=0:a=1[out]",
        "-map",
        "[out]",
        "-ar",
        "16000",
        "-ac",
        "1",
        str(audio_path),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode("utf-8", errors="ignore")

    analyzer = AudioDynamicsAnalyzer()
    profile = await analyzer.analyze_file(audio_path)
    assert profile.duration_sec >= 8.5

    quiet_score, quiet_peak = profile.score_window(0.0, 2.5)
    loud_score, loud_peak = profile.score_window(5.5, 8.5)
    assert loud_peak > quiet_peak + 15.0
    assert loud_score > quiet_score

    pause_pt = profile.find_quietest_pause(4.0, search_before=1.5, search_after=1.5)
    assert 3.0 <= pause_pt <= 5.0


def test_extract_json_from_llm_fence() -> None:
    raw = """Вот результат анализа:
```json
{
  "moments": [
    {
      "start_sec": 12.0,
      "end_sec": 42.0,
      "category": "Спор / Дебаты",
      "llm_score": 91,
      "title": "Жаркий спор про патч",
      "reason": "Конфликт мнений между стримером и чатом."
    }
  ]
}
```"""
    parsed = extract_json_object(raw)
    assert len(parsed["moments"]) == 1
    assert parsed["moments"][0]["llm_score"] == 91


@pytest.mark.asyncio
async def test_highlight_engine_smart_clipping_and_dedup() -> None:
    # Фраза 1: 10.0 - 14.0, пауза 14.0 - 15.2, Фраза 2: 15.2 - 38.0, пауза 38.0 - 40.0
    words = [
        WordTimestamp("Сначала", 10.0, 11.0),
        WordTimestamp("объясню", 11.1, 12.5),
        WordTimestamp("ситуацию", 12.6, 13.9),
        # естественная пауза 1.3s
        WordTimestamp("Но", 15.2, 15.5),
        WordTimestamp("ты", 15.6, 16.0),
        WordTimestamp("вообще", 16.1, 17.0),
        WordTimestamp("не", 17.1, 17.4),
        WordTimestamp("прав", 17.5, 18.4),
        WordTimestamp("в", 18.5, 18.7),
        WordTimestamp("этом", 18.8, 19.6),
        WordTimestamp("споре", 19.7, 21.0),
        WordTimestamp("потому", 22.0, 23.0),
        WordTimestamp("что", 23.1, 24.0),
        WordTimestamp("факты", 24.1, 25.5),
        WordTimestamp("говорят", 25.6, 27.0),
        WordTimestamp("обратное", 27.1, 37.8),
        # естественная пауза в конце
        WordTimestamp("Ладно", 39.5, 40.2),
    ]
    transcript = TranscriptResult(
        language="ru",
        duration_sec=50.0,
        segments=[
            TranscriptSegment(10.0, 13.9, "Сначала объясню ситуацию", words[:3]),
            TranscriptSegment(15.2, 37.8, "Но ты вообще не прав в этом споре...", words[3:16]),
            TranscriptSegment(39.5, 40.2, "Ладно", words[16:]),
        ],
        words=words,
    )
    audio_profile = AudioProfile(
        duration_sec=50.0,
        median_rms_db=-28.0,
        bins_1s=[],
        sub_bins_100ms_db=[],
    )
    chat_msgs = [
        ChatMessage(timestamp_sec=20.0 + i * 0.3, username=f"u{i}", text="ФАКТ СПОР ?!")
        for i in range(20)
    ]

    mock_llm = LLMEvaluator()
    # Возвращаем два перекрывающихся кандидата — движок должен объединить и выровнять границы по паузам
    mock_llm.evaluate_window = AsyncMock(  # type: ignore[method-assign]
        return_value=[
            LLMCandidateMoment(
                start_sec=15.4,
                end_sec=30.0,
                category=ClipCategory.debate,
                llm_score=86,
                title="Жесткий спор в прямом эфире",
                reason="Острая аргументация с неожиданным поворотом.",
            ),
            LLMCandidateMoment(
                start_sec=26.0,
                end_sec=37.5,
                category=ClipCategory.debate,
                llm_score=90,
                title="Кульминация конфликта",
                reason="Финальная развязка спора.",
            ),
        ]
    )

    engine = HighlightEngine(llm_evaluator=mock_llm)
    results = await engine.find_highlights(
        streamer_name="Tester",
        transcript=transcript,
        audio_profile=audio_profile,
        chat_messages=chat_msgs,
        llm_config=LLMConfig(provider=LLMProvider.openai, api_key="sk-test", model="gpt-4o-mini"),
        highlight_cfg=HighlightConfig(
            min_ai_score=60,
            min_clip_duration_sec=20,
            max_clip_duration_sec=90,
            context_pre_roll_sec=4.0,
        ),
        timeline_start_sec=0.0,
        timeline_end_sec=50.0,
    )

    assert len(results) == 1
    clip = results[0]
    assert clip.category == ClipCategory.debate
    assert clip.ai_score >= 60
    # Не режем внутри слова "объясню" или "обратное" — граница привязана к паузе
    assert clip.start_sec <= 14.2
    assert clip.end_sec >= 37.8
    assert 20.0 <= clip.duration_sec <= 90.0
    assert len(clip.words_rebased) > 0


@pytest.mark.asyncio
async def test_video_editor_trim_and_vertical_with_subtitles(tmp_path: Path) -> None:
    src_mp4 = tmp_path / "source.mp4"
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x1f1f2e:s=1280x720:d=5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=5",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(src_mp4),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode("utf-8", errors="ignore")

    words = [
        {"word": "Привет", "start": 0.2, "end": 0.8},
        {"word": "стрим", "start": 0.9, "end": 1.4},
        {"word": "проверка", "start": 1.5, "end": 2.3},
        {"word": "нарезки", "start": 2.4, "end": 3.2},
    ]
    ass_text = build_ass_subtitles(words)
    assert "Dialogue: 0," in ass_text

    editor = VideoEditorService()
    trimmed = tmp_path / "trimmed.mp4"
    await editor.trim_clip(src_mp4, trimmed, start_sec=0.5, end_sec=3.5)
    assert trimmed.exists() and trimmed.stat().st_size > 1000

    shifted = editor.shift_words_for_trim(words, 0.5, 3.5)
    assert shifted[0]["start"] == 0.0

    vert = tmp_path / "vertical_9x16.mp4"
    await editor.render_vertical_9x16(
        trimmed,
        vert,
        crop_mode="center_blur",
        words_json=shifted,
        burn_subtitles=True,
    )
    storage = StorageManager(tmp_path / "storage")
    meta = await storage.probe_media(vert)
    assert meta.width == 1080
    assert meta.height == 1920
    assert 2.5 <= meta.duration_sec <= 3.5
