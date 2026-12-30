from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path
from typing import Any, Optional

from app.config import get_settings

logger = logging.getLogger(__name__)


def _format_ass_time(seconds: float) -> str:
    sec = max(0.0, seconds)
    hours = int(sec // 3600)
    minutes = int((sec % 3600) // 60)
    rem = sec % 60.0
    cs = int(round((rem - int(rem)) * 100))
    whole_sec = int(rem)
    if cs >= 100:
        cs = 0
        whole_sec += 1
    return f"{hours}:{minutes:02d}:{whole_sec:02d}.{cs:02d}"


def build_ass_subtitles(
    words_json: list[dict[str, Any]],
    *,
    max_words_per_line: int = 3,
    play_res_x: int = 1080,
    play_res_y: int = 1920,
) -> str:
    """
    Генерирует стилизованный ASS-файл с динамическими короткими субтитрами
    для вертикального формата 9:16 (Shorts / Reels / TikTok).
    """
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {play_res_x}\n"
        f"PlayResY: {play_res_y}\n"
        "WrapStyle: 0\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Shorts,DejaVu Sans,68,&H00FFFFFF,&H0000FFFF,&H00101018,&H80000000,"
        "-1,0,0,0,100,100,0,0,1,5,2,2,60,60,260,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    clean_words = [
        w for w in words_json if isinstance(w, dict) and str(w.get("word", "")).strip()
    ]
    if not clean_words:
        return header

    events: list[str] = []
    chunk: list[dict[str, Any]] = []

    for w in clean_words:
        if chunk:
            prev_end = float(chunk[-1].get("end", 0.0))
            cur_start = float(w.get("start", 0.0))
            gap = cur_start - prev_end
            if len(chunk) >= max_words_per_line or gap > 0.65:
                events.append(_chunk_to_ass_dialogue(chunk))
                chunk = []
        chunk.append(w)

    if chunk:
        events.append(_chunk_to_ass_dialogue(chunk))

    return header + "\n".join(events) + "\n"


def _chunk_to_ass_dialogue(chunk: list[dict[str, Any]]) -> str:
    start = float(chunk[0].get("start", 0.0))
    end = max(start + 0.25, float(chunk[-1].get("end", start + 0.4)))
    text = " ".join(str(w.get("word", "")).strip() for w in chunk)
    text = text.replace("{", "(").replace("}", ")").replace("\n", " ")
    return f"Dialogue: 0,{_format_ass_time(start)},{_format_ass_time(end)},Shorts,,0,0,0,,{text}"


class VideoEditorService:
    """FFmpeg-движок для точной подрезки клипов и конвертации в 9:16 с субтитрами."""

    def __init__(self, ffmpeg_bin: Optional[str] = None) -> None:
        self._ffmpeg_bin = ffmpeg_bin or get_settings().ffmpeg_bin

    async def trim_clip(
        self,
        src_path: Path,
        output_path: Path,
        *,
        start_sec: float,
        end_sec: float,
    ) -> Path:
        if not src_path.exists():
            raise FileNotFoundError(f"Исходный клип не найден: {src_path}")
        duration = max(1.0, end_sec - start_sec)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            self._ffmpeg_bin,
            "-y",
            "-ss",
            f"{max(0.0, start_sec):.3f}",
            "-i",
            str(src_path),
            "-t",
            f"{duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(output_path),
        ]
        await self._run_ffmpeg(cmd)
        return output_path

    async def render_vertical_9x16(
        self,
        src_path: Path,
        output_path: Path,
        *,
        crop_mode: str = "center_blur",
        words_json: Optional[list[dict[str, Any]]] = None,
        burn_subtitles: bool = True,
    ) -> Path:
        if not src_path.exists():
            raise FileNotFoundError(f"Исходный клип не найден: {src_path}")
        output_path.parent.mkdir(parents=True, exist_ok=True)

        work_dir = output_path.parent
        ass_filename: Optional[str] = None
        ass_path: Optional[Path] = None

        if burn_subtitles and words_json:
            ass_filename = f"subs_{uuid.uuid4().hex[:8]}.ass"
            ass_path = work_dir / ass_filename
            ass_content = build_ass_subtitles(words_json)
            ass_path.write_text(ass_content, encoding="utf-8")

        if crop_mode == "center_crop":
            base_filter = "[0:v]scale=-2:1920,crop=1080:1920:(iw-1080)/2:0"
        else:
            # Размытый вертикальный фон + четкий центрированный 16:9 кадр
            base_filter = (
                "[0:v]split=2[bg][fg];"
                "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,boxblur=25:5[bg_blur];"
                "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_scaled];"
                "[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2"
            )

        if ass_filename:
            filter_complex = f"{base_filter},ass={ass_filename}[vout]"
        else:
            filter_complex = f"{base_filter}[vout]"

        cmd = [
            self._ffmpeg_bin,
            "-y",
            "-i",
            str(src_path.resolve()),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            str(output_path.resolve()),
        ]

        try:
            # Запуск с cwd=work_dir исключает проблемы экранирования Windows-путей в фильтре ass=
            await self._run_ffmpeg(cmd, cwd=work_dir)
        finally:
            if ass_path and ass_path.exists():
                ass_path.unlink(missing_ok=True)

        return output_path

    async def merge_clips(
        self,
        clip_paths: list[Path],
        output_path: Path,
        *,
        target_width: int = 1920,
        target_height: int = 1080,
    ) -> Path:
        """Склеивает выбранные клипы в одно полноценное MP4-видео с единым разрешением и звуком."""
        valid = [p for p in clip_paths if p.exists() and p.stat().st_size > 0]
        if not valid:
            raise FileNotFoundError("Нет доступных видеофайлов для склейки.")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        cmd: list[str] = [self._ffmpeg_bin, "-y"]
        filter_parts: list[str] = []
        concat_inputs: list[str] = []

        for idx, p in enumerate(valid):
            cmd.extend(["-i", str(p.resolve())])
            filter_parts.append(
                f"[{idx}:v]scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,"
                f"pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p[v{idx}];"
                f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{idx}]"
            )
            concat_inputs.append(f"[v{idx}][a{idx}]")

        n = len(valid)
        filter_complex = ";".join(filter_parts) + f";{''.join(concat_inputs)}concat=n={n}:v=1:a=1[vout][aout]"

        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                str(output_path.resolve()),
            ]
        )
        await self._run_ffmpeg(cmd)
        return output_path

    @staticmethod
    def shift_words_for_trim(
        words_json: list[dict[str, Any]],
        trim_start_sec: float,
        trim_end_sec: float,
    ) -> list[dict[str, Any]]:
        shifted: list[dict[str, Any]] = []
        new_dur = max(0.0, trim_end_sec - trim_start_sec)
        for item in words_json or []:
            if not isinstance(item, dict):
                continue
            w_start = float(item.get("start", 0.0))
            w_end = float(item.get("end", 0.0))
            if w_end < trim_start_sec or w_start > trim_end_sec:
                continue
            rel_start = max(0.0, w_start - trim_start_sec)
            rel_end = min(new_dur, max(rel_start + 0.05, w_end - trim_start_sec))
            shifted.append(
                {
                    "word": str(item.get("word", "")).strip(),
                    "start": round(rel_start, 3),
                    "end": round(rel_end, 3),
                }
            )
        return shifted

    @staticmethod
    async def _run_ffmpeg(cmd: list[str], cwd: Optional[Path] = None) -> None:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd) if cwd else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="ignore").strip()
            raise RuntimeError(f"FFmpeg error ({proc.returncode}): {err[-600:]}")
