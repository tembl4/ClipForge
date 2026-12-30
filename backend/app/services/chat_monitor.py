from __future__ import annotations

import asyncio
import logging
import math
import random
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

import httpx
import websockets

logger = logging.getLogger(__name__)

TWITCH_IRC_WS_URL = "wss://irc-ws.chat.twitch.tv:443"
TWITCH_GQL_URL = "https://gql.twitch.tv/gql"
# Публичный Client-ID веб-плеера Twitch для чтения публичных комментариев VOD (GQL)
TWITCH_PUBLIC_GQL_CLIENT_ID = "kimne78kx3ncx6brki4mv6wki5h1ko"

PRIVMSG_RE = re.compile(
    r"^(?:@(?P<tags>[^ ]+) )?:(?P<user>[^!]+)![^ ]+ PRIVMSG #(?P<channel>[^ ]+) :(?P<msg>.*)$"
)
TWITCH_CLIP_URL_RE = re.compile(
    r"https?://(?:clips\.twitch\.tv/[A-Za-z0-9_-]+|(?:www\.)?twitch\.tv/[A-Za-z0-9_]+/clip/[A-Za-z0-9_-]+)"
)

HUMOR_TOKENS = {
    "kekw", "omegalul", "lul", "lulw", "haha", "hahaha", "xd", "lol", "lmao",
    "ахах", "ахаха", "ахахаха", "хаха", "ору", "рофл", "ор", "угар", "кек",
    "pepega", "kek", "lulwut", "ez", "rip",
}

HYPE_TOKENS = {
    "pog", "poggers", "pogchamp", "pagman", "monkas", "monkaw", "wtf", "shock",
    "шок", "жесть", "пиздец", "офигеть", "вау", "имба", "че", "чел", "нереально",
    "holy", "insane", "clutch", "w", "f",
}

DEBATE_TOKENS = {
    "факт", "факты", "бред", "чушь", "спор", "согл", "не согл", "база", "кринж",
    "байт", "прав", "неправ", "переобулся", "осуждаю", "аргумент", "ложь",
    "cap", "nocap", "based", "cringe", "true", "false", "disagree", "copium",
}


@dataclass(slots=True)
class ChatMessage:
    timestamp_sec: float  # Для Live: epoch/session offset; для VOD: offset от начала VOD (сек)
    username: str
    text: str
    emote_count: int = 0


@dataclass(slots=True)
class ChatWindowMetrics:
    chat_score: int
    message_count: int
    avg_msg_rate: float
    peak_msg_rate: float
    baseline_msg_rate: float
    humor_hits: int
    hype_hits: int
    debate_hits: int
    sample_messages: list[str] = field(default_factory=list)


def _parse_irc_tags(raw_tags: Optional[str]) -> dict[str, str]:
    if not raw_tags:
        return {}
    result: dict[str, str] = {}
    for pair in raw_tags.split(";"):
        if "=" in pair:
            k, v = pair.split("=", 1)
            result[k] = v
    return result


def _count_twitch_emotes(emotes_tag: str) -> int:
    if not emotes_tag:
        return 0
    total = 0
    for entry in emotes_tag.split("/"):
        if ":" in entry:
            _, spans = entry.split(":", 1)
            total += len(spans.split(","))
    return total


class ChatAnalyzer:
    """Анализ всплесков активности чата, сентимента эмоутов и дискуссионных триггеров."""

    @staticmethod
    def _classify_message(msg: ChatMessage) -> tuple[int, int, int, int]:
        """Возвращает (humor, hype, debate, punct_intensity)."""
        text_lower = msg.text.lower()
        words = set(re.findall(r"[a-zа-яё0-9_]+", text_lower))

        humor = len(words & HUMOR_TOKENS)
        if any(sub in text_lower for sub in ("ахах", "хаха", "kekw", "omegalul", "lul")):
            humor = max(humor, 1)

        hype = len(words & HYPE_TOKENS)
        debate = len(words & DEBATE_TOKENS)

        question_burst = 1 if ("?" in msg.text or "!" in msg.text) else 0
        caps_letters = sum(1 for ch in msg.text if ch.isupper())
        if len(msg.text) >= 6 and caps_letters / len(msg.text) >= 0.65:
            hype += 1
        if "?" in msg.text:
            debate += 1

        return humor, hype, debate, question_burst

    @classmethod
    def compute_baseline_rate(
        cls,
        messages: list[ChatMessage],
        range_start: Optional[float] = None,
        range_end: Optional[float] = None,
    ) -> float:
        if not messages:
            return 0.0
        start = range_start if range_start is not None else messages[0].timestamp_sec
        end = range_end if range_end is not None else messages[-1].timestamp_sec
        span = max(1.0, end - start)
        return len(messages) / span

    @classmethod
    def score_window(
        cls,
        messages: list[ChatMessage],
        start_sec: float,
        end_sec: float,
        baseline_rate: Optional[float] = None,
    ) -> ChatWindowMetrics:
        window_msgs = [m for m in messages if start_sec <= m.timestamp_sec <= end_sec]
        duration = max(1.0, end_sec - start_sec)

        if not window_msgs:
            return ChatWindowMetrics(
                chat_score=0,
                message_count=0,
                avg_msg_rate=0.0,
                peak_msg_rate=0.0,
                baseline_msg_rate=baseline_rate or 0.0,
                humor_hits=0,
                hype_hits=0,
                debate_hits=0,
                sample_messages=[],
            )

        base = baseline_rate if baseline_rate is not None else cls.compute_baseline_rate(messages)
        base = max(base, 0.25)

        # Бины по 5 секунд с шагом 1 секунда для поиска пика сообщений в секунду
        sec_counts: dict[int, int] = {}
        humor_hits = 0
        hype_hits = 0
        debate_hits = 0
        emote_hits = 0

        for m in window_msgs:
            sec_idx = int(m.timestamp_sec)
            sec_counts[sec_idx] = sec_counts.get(sec_idx, 0) + 1
            h, hy, deb, _ = cls._classify_message(m)
            humor_hits += h
            hype_hits += hy
            debate_hits += deb
            emote_hits += m.emote_count

        peak_5s_rate = 0.0
        start_i = int(math.floor(start_sec))
        end_i = int(math.ceil(end_sec))
        for s in range(start_i, end_i + 1):
            burst = sum(sec_counts.get(k, 0) for k in range(s, s + 5)) / 5.0
            if burst > peak_5s_rate:
                peak_5s_rate = burst

        avg_rate = len(window_msgs) / duration
        spike_ratio = peak_5s_rate / base

        # Нормализация баллов 0..100:
        # 1) Относительный спайк скорости (до 55 баллов)
        spike_component = min(55.0, max(0.0, (spike_ratio - 1.0) * 18.0))
        # 2) Абсолютная плотность пика (до 20 баллов — для крупных каналов/высокой активности)
        density_component = min(20.0, peak_5s_rate * 3.5)
        # 3) Эмоциональный/эмоут сентимент и споры (до 25 баллов)
        sentiment_density = (humor_hits + hype_hits + debate_hits + emote_hits * 0.5) / max(1, len(window_msgs))
        sentiment_component = min(25.0, sentiment_density * 28.0 + min(10.0, (humor_hits + debate_hits) * 0.6))

        total_score = int(round(min(100.0, spike_component + density_component + sentiment_component)))

        # Берем до 8 наиболее репрезентативных сообщений для контекста LLM
        step = max(1, len(window_msgs) // 8)
        samples = [f"{m.username}: {m.text}" for m in window_msgs[::step][:8]]

        return ChatWindowMetrics(
            chat_score=total_score,
            message_count=len(window_msgs),
            avg_msg_rate=round(avg_rate, 3),
            peak_msg_rate=round(peak_5s_rate, 3),
            baseline_msg_rate=round(base, 3),
            humor_hits=humor_hits,
            hype_hits=hype_hits,
            debate_hits=debate_hits,
            sample_messages=samples,
        )


class LiveChatMonitor:
    """
    Постоянное асинхронное подключение к Twitch IRC WebSocket в режиме реального времени.
    Собирает сообщения в скользящее окно с авто-переподключением при обрывах.
    """

    def __init__(self, channel_login: str, retention_minutes: int = 20) -> None:
        self.channel_login = channel_login.lower().lstrip("#")
        self.retention_sec = max(300, retention_minutes * 60)
        self._messages: deque[ChatMessage] = deque()
        self._running = False
        self._task: Optional[asyncio.Task[None]] = None
        self.connected = False
        self.last_error: Optional[str] = None
        self._session_start_mono = time.monotonic()

    @property
    def session_elapsed_sec(self) -> float:
        return time.monotonic() - self._session_start_mono

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._session_start_mono = time.monotonic()
        self._task = asyncio.create_task(self._run_loop(), name=f"irc-{self.channel_login}")

    async def stop(self) -> None:
        self._running = False
        self.connected = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    def current_rate(self, window_sec: float = 10.0) -> float:
        now = self.session_elapsed_sec
        cutoff = now - window_sec
        recent = sum(1 for m in self._messages if m.timestamp_sec >= cutoff)
        return round(recent / max(1.0, window_sec), 2)

    def get_messages_snapshot(
        self,
        start_sec: Optional[float] = None,
        end_sec: Optional[float] = None,
    ) -> list[ChatMessage]:
        items = list(self._messages)
        if start_sec is not None:
            items = [m for m in items if m.timestamp_sec >= start_sec]
        if end_sec is not None:
            items = [m for m in items if m.timestamp_sec <= end_sec]
        return items

    @staticmethod
    def extract_clip_urls(messages: list[ChatMessage]) -> list[str]:
        urls: list[str] = []
        seen: set[str] = set()
        for m in messages:
            for match in TWITCH_CLIP_URL_RE.findall(m.text):
                if match not in seen:
                    seen.add(match)
                    urls.append(match)
        return urls

    def _prune_old(self, current_ts: float) -> None:
        cutoff = current_ts - self.retention_sec
        while self._messages and self._messages[0].timestamp_sec < cutoff:
            self._messages.popleft()

    async def _run_loop(self) -> None:
        backoff = 1.5
        while self._running:
            try:
                async with websockets.connect(
                    TWITCH_IRC_WS_URL,
                    ping_interval=30,
                    ping_timeout=15,
                    close_timeout=5,
                ) as ws:
                    anon_nick = f"justinfan{random.randint(10000, 99999)}"
                    await ws.send("CAP REQ :twitch.tv/tags twitch.tv/commands")
                    await ws.send("PASS SCHMOOPIIE")
                    await ws.send(f"NICK {anon_nick}")
                    await ws.send(f"JOIN #{self.channel_login}")

                    self.connected = True
                    self.last_error = None
                    backoff = 1.5
                    logger.info("Подключен к Live-чату #%s", self.channel_login)

                    async for raw_frame in ws:
                        if not self._running:
                            break
                        for line in str(raw_frame).splitlines():
                            line = line.strip()
                            if not line:
                                continue
                            if line.startswith("PING"):
                                pong = line.replace("PING", "PONG", 1)
                                await ws.send(pong)
                                continue
                            match = PRIVMSG_RE.match(line)
                            if match:
                                tags = _parse_irc_tags(match.group("tags"))
                                ts = self.session_elapsed_sec
                                display = tags.get("display-name") or match.group("user")
                                emotes = _count_twitch_emotes(tags.get("emotes", ""))
                                self._messages.append(
                                    ChatMessage(
                                        timestamp_sec=ts,
                                        username=display,
                                        text=match.group("msg").strip(),
                                        emote_count=emotes,
                                    )
                                )
                                self._prune_old(ts)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
                logger.warning(
                    "Обрыв чата #%s (%s). Переподключение через %.1fs",
                    self.channel_login,
                    exc,
                    backoff,
                )
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 1.8)

        self.connected = False


async def fetch_vod_chat_logs(
    vod_id: str,
    range_start_sec: float = 0.0,
    range_end_sec: Optional[float] = None,
    max_pages: int = 250,
) -> list[ChatMessage]:
    """
    Загружает историю чата Twitch VOD для заданного интервала времени (без скачивания видео).
    При недоступности чата возвращает пустой список без прерывания анализа.
    """
    if not vod_id or not vod_id.isdigit():
        return []

    messages: list[ChatMessage] = []
    cursor: Optional[str] = None
    offset_sec = max(0, int(range_start_sec))
    headers = {
        "Client-ID": TWITCH_PUBLIC_GQL_CLIENT_ID,
        "Content-Type": "application/json",
    }

    query = """
    query($videoID: ID!, $contentOffsetSeconds: Int, $cursor: Cursor) {
      video(id: $videoID) {
        comments(contentOffsetSeconds: $contentOffsetSeconds, after: $cursor) {
          edges {
            cursor
            node {
              contentOffsetSeconds
              commenter {
                displayName
                login
              }
              message {
                fragments {
                  text
                  emote {
                    emoteID
                  }
                }
              }
            }
          }
          pageInfo {
            hasNextPage
          }
        }
      }
    }
    """

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            for page in range(max_pages):
                variables: dict[str, object] = {"videoID": str(vod_id)}
                if cursor:
                    variables["cursor"] = cursor
                else:
                    variables["contentOffsetSeconds"] = offset_sec

                resp = await client.post(
                    TWITCH_GQL_URL,
                    headers=headers,
                    json={"query": query, "variables": variables},
                )
                if resp.status_code != 200:
                    logger.warning("Twitch GQL chat returned %s for VOD %s", resp.status_code, vod_id)
                    break

                payload = resp.json()
                video_data = (payload.get("data") or {}).get("video")
                if not video_data or not video_data.get("comments"):
                    break

                comments = video_data["comments"]
                edges = comments.get("edges") or []
                if not edges:
                    break

                stop_paging = False
                for edge in edges:
                    node = edge.get("node") or {}
                    ts = float(node.get("contentOffsetSeconds") or 0.0)
                    if ts < range_start_sec:
                        continue
                    if range_end_sec is not None and ts > range_end_sec:
                        stop_paging = True
                        break

                    commenter = node.get("commenter") or {}
                    username = commenter.get("displayName") or commenter.get("login") or "viewer"
                    fragments = (node.get("message") or {}).get("fragments") or []
                    text_parts = []
                    emote_cnt = 0
                    for frag in fragments:
                        if frag.get("text"):
                            text_parts.append(frag["text"])
                        if frag.get("emote"):
                            emote_cnt += 1
                    text = "".join(text_parts).strip()
                    if text:
                        messages.append(
                            ChatMessage(
                                timestamp_sec=ts,
                                username=username,
                                text=text,
                                emote_count=emote_cnt,
                            )
                        )
                    cursor = edge.get("cursor")

                has_next = bool((comments.get("pageInfo") or {}).get("hasNextPage"))
                if stop_paging or not has_next or not cursor:
                    break
                if page % 10 == 9:
                    await asyncio.sleep(0.05)
    except Exception as exc:
        logger.warning("Не удалось загрузить чат для VOD %s: %s", vod_id, exc)

    return messages
