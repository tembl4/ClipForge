from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

TWITCH_OAUTH_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_HELIX_BASE = "https://api.twitch.tv/helix"

DURATION_RE = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
VOD_URL_RE = re.compile(r"twitch\.tv/videos/(\d+)")
CHANNEL_LOGIN_RE = re.compile(r"^[a-zA-Z0-9_]{2,32}$")


def parse_twitch_login(channel_or_url: str) -> str:
    """Извлекает логин Twitch из ника, @ника или URL канала."""
    raw = channel_or_url.strip()
    if raw.startswith("@"):
        raw = raw[1:]

    if "twitch.tv" in raw.lower():
        if not raw.lower().startswith(("http://", "https://")):
            raw = f"https://{raw}"
        parsed = urlparse(raw)
        parts = [p for p in parsed.path.split("/") if p]
        if not parts:
            raise ValueError(f"Не удалось извлечь логин канала из URL: {channel_or_url}")
        candidate = parts[0].lower()
        if candidate in {"videos", "directory", "settings", "subscriptions"}:
            raise ValueError(f"Указана ссылка не на канал стримера: {channel_or_url}")
        raw = candidate

    login = raw.lower()
    if not CHANNEL_LOGIN_RE.match(login):
        raise ValueError(f"Некорректный логин Twitch: '{channel_or_url}'")
    return login


def parse_twitch_vod_id(vod_url_or_id: str) -> Optional[str]:
    raw = vod_url_or_id.strip()
    if raw.isdigit():
        return raw
    match = VOD_URL_RE.search(raw)
    return match.group(1) if match else None


def parse_twitch_duration(duration_str: str) -> float:
    """Преобразует формат Twitch '2h15m30s' в секунды."""
    if not duration_str:
        return 0.0
    match = DURATION_RE.fullmatch(duration_str.strip())
    if not match:
        return 0.0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return float(hours * 3600 + minutes * 60 + seconds)


@dataclass(slots=True)
class TwitchUserInfo:
    user_id: str
    login: str
    display_name: str
    profile_image_url: Optional[str]


@dataclass(slots=True)
class TwitchStreamInfo:
    stream_id: str
    user_id: str
    user_login: str
    user_name: str
    game_name: str
    title: str
    viewer_count: int
    started_at: Optional[datetime]


@dataclass(slots=True)
class TwitchVodInfo:
    vod_id: str
    user_id: str
    user_login: str
    user_name: str
    title: str
    url: str
    duration_seconds: float
    published_at: Optional[datetime]
    thumbnail_url: Optional[str]
    view_count: int


class TwitchAPIError(RuntimeError):
    """Ошибка взаимодействия с Twitch Helix / OAuth."""


class TwitchAPIClient:
    """
    Асинхронный клиент Twitch Helix API с автоматическим кешированием OAuth App Token
    и fallback-резолвингом метаданных VOD через yt-dlp при отсутствии ключей.
    """

    def __init__(self) -> None:
        self._access_token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._token_creds: tuple[str, str] = ("", "")
        self._lock = asyncio.Lock()

    async def _get_app_token(self, client_id: str, client_secret: str) -> str:
        if not client_id or not client_secret:
            raise TwitchAPIError(
                "Не заданы Twitch Client ID / Client Secret. Укажите их во вкладке «Настройки»."
            )

        async with self._lock:
            now = time.monotonic()
            if (
                self._access_token
                and self._token_creds == (client_id, client_secret)
                and now < self._token_expires_at - 60
            ):
                return self._access_token

            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    TWITCH_OAUTH_URL,
                    data={
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "grant_type": "client_credentials",
                    },
                )
                if resp.status_code != 200:
                    raise TwitchAPIError(
                        f"Ошибка авторизации Twitch OAuth ({resp.status_code}): {resp.text}"
                    )
                payload = resp.json()
                token = payload["access_token"]
                expires_in = int(payload.get("expires_in", 3600))
                self._access_token = token
                self._token_expires_at = now + expires_in
                self._token_creds = (client_id, client_secret)
                return token

    async def _helix_get(
        self,
        endpoint: str,
        params: list[tuple[str, str]],
        client_id: str,
        client_secret: str,
    ) -> dict[str, Any]:
        token = await self._get_app_token(client_id, client_secret)
        headers = {
            "Client-ID": client_id,
            "Authorization": f"Bearer {token}",
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(f"{TWITCH_HELIX_BASE}{endpoint}", params=params, headers=headers)
            if resp.status_code == 401:
                # Токен мог быть отозван — сбрасываем кеш и повторяем один раз
                self._access_token = None
                token = await self._get_app_token(client_id, client_secret)
                headers["Authorization"] = f"Bearer {token}"
                resp = await client.get(f"{TWITCH_HELIX_BASE}{endpoint}", params=params, headers=headers)

            if resp.status_code != 200:
                raise TwitchAPIError(f"Twitch Helix {endpoint} error ({resp.status_code}): {resp.text}")
            return resp.json()

    async def get_users(
        self,
        logins: list[str],
        client_id: str,
        client_secret: str,
    ) -> dict[str, TwitchUserInfo]:
        if not logins:
            return {}
        params = [("login", login.lower()) for login in logins[:100]]
        data = await self._helix_get("/users", params, client_id, client_secret)
        result: dict[str, TwitchUserInfo] = {}
        for item in data.get("data", []):
            login = item["login"].lower()
            result[login] = TwitchUserInfo(
                user_id=item["id"],
                login=login,
                display_name=item.get("display_name") or login,
                profile_image_url=item.get("profile_image_url"),
            )
        return result

    async def get_live_streams(
        self,
        logins: list[str],
        client_id: str,
        client_secret: str,
    ) -> dict[str, TwitchStreamInfo]:
        if not logins:
            return {}
        result: dict[str, TwitchStreamInfo] = {}
        # Helix ограничивает user_login до 100 штук на запрос
        for offset in range(0, len(logins), 100):
            batch = logins[offset : offset + 100]
            params = [("user_login", login.lower()) for login in batch]
            data = await self._helix_get("/streams", params, client_id, client_secret)
            for item in data.get("data", []):
                if item.get("type") != "live":
                    continue
                started_raw = item.get("started_at")
                started_at = (
                    datetime.fromisoformat(started_raw.replace("Z", "+00:00"))
                    if started_raw
                    else None
                )
                login = item["user_login"].lower()
                result[login] = TwitchStreamInfo(
                    stream_id=item["id"],
                    user_id=item["user_id"],
                    user_login=login,
                    user_name=item.get("user_name") or login,
                    game_name=item.get("game_name") or "",
                    title=item.get("title") or "",
                    viewer_count=int(item.get("viewer_count") or 0),
                    started_at=started_at,
                )
        return result

    async def get_channel_vods(
        self,
        user_id: str,
        client_id: str,
        client_secret: str,
        first: int = 20,
    ) -> list[TwitchVodInfo]:
        params = [
            ("user_id", user_id),
            ("type", "archive"),
            ("first", str(min(max(first, 1), 100))),
        ]
        data = await self._helix_get("/videos", params, client_id, client_secret)
        return [self._parse_helix_video(item) for item in data.get("data", [])]

    async def get_vod_by_id(
        self,
        vod_id: str,
        client_id: str,
        client_secret: str,
    ) -> Optional[TwitchVodInfo]:
        data = await self._helix_get("/videos", [("id", vod_id)], client_id, client_secret)
        items = data.get("data", [])
        if not items:
            return None
        return self._parse_helix_video(items[0])

    @staticmethod
    def _parse_helix_video(item: dict[str, Any]) -> TwitchVodInfo:
        thumb = item.get("thumbnail_url") or ""
        if thumb:
            thumb = thumb.replace("%{width}", "640").replace("%{height}", "360")
        pub_raw = item.get("published_at") or item.get("created_at")
        pub_dt = (
            datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
            if pub_raw
            else None
        )
        return TwitchVodInfo(
            vod_id=item["id"],
            user_id=item.get("user_id", ""),
            user_login=(item.get("user_login") or "").lower(),
            user_name=item.get("user_name") or item.get("user_login") or "streamer",
            title=item.get("title") or "Twitch VOD",
            url=item.get("url") or f"https://www.twitch.tv/videos/{item['id']}",
            duration_seconds=parse_twitch_duration(item.get("duration", "")),
            published_at=pub_dt,
            thumbnail_url=thumb or None,
            view_count=int(item.get("view_count") or 0),
        )

    async def resolve_vod_metadata(
        self,
        vod_url: str,
        client_id: str = "",
        client_secret: str = "",
    ) -> TwitchVodInfo:
        """
        Получает метаданные VOD через Helix API (если есть ключи),
        а при их отсутствии или для произвольной ссылки использует yt-dlp --dump-single-json.
        """
        vod_id = parse_twitch_vod_id(vod_url)
        if vod_id and client_id and client_secret:
            try:
                info = await self.get_vod_by_id(vod_id, client_id, client_secret)
                if info is not None:
                    return info
            except Exception as exc:
                logger.warning("Helix VOD lookup failed, falling back to yt-dlp: %s", exc)

        ytdlp_bin = get_settings().ytdlp_bin
        cmd = [ytdlp_bin, "--dump-single-json", "--no-playlist", "--no-warnings", vod_url]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="ignore").strip()
            raise TwitchAPIError(f"Не удалось получить информацию о VOD ({vod_url}): {err}")

        payload = json.loads(stdout.decode("utf-8", errors="replace"))
        uploader_id = (payload.get("uploader_id") or payload.get("channel") or "streamer").lower()
        return TwitchVodInfo(
            vod_id=str(payload.get("id") or vod_id or ""),
            user_id="",
            user_login=uploader_id,
            user_name=payload.get("uploader") or uploader_id,
            title=payload.get("title") or "Twitch VOD",
            url=payload.get("webpage_url") or vod_url,
            duration_seconds=float(payload.get("duration") or 0.0),
            published_at=None,
            thumbnail_url=payload.get("thumbnail"),
            view_count=int(payload.get("view_count") or 0),
        )

    async def probe_live_via_streamlink(self, login: str) -> bool:
        """Резервная проверка статуса эфира без API-ключей через streamlink --json."""
        streamlink_bin = get_settings().streamlink_bin
        venv_sl = Path(sys.executable).resolve().parent / "streamlink.exe"
        if venv_sl.exists():
            streamlink_bin = str(venv_sl)
        cmd = [streamlink_bin, "--json", f"https://www.twitch.tv/{login}"]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode != 0:
                return False
            data = json.loads(stdout.decode("utf-8", errors="replace"))
            return bool(data.get("streams"))
        except Exception:
            return False

    async def get_live_streams_public_gql(self, logins: list[str]) -> dict[str, TwitchStreamInfo]:
        """Публичная проверка Live-статуса, игры и зрителей через Twitch GQL (без 2FA и API-ключей)."""
        if not logins:
            return {}
        gql_url = "https://gql.twitch.tv/gql"
        headers = {
            "Client-ID": "kimne78kx3ncx6brki4mv6wki5h1ko",
            "Content-Type": "application/json",
        }
        query = """
        query($login: String!) {
          user(login: $login) {
            id
            login
            displayName
            stream {
              id
              title
              viewersCount
              createdAt
              game { name }
            }
          }
        }
        """
        result: dict[str, TwitchStreamInfo] = {}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                for login in logins:
                    resp = await client.post(
                        gql_url,
                        headers=headers,
                        json={"query": query, "variables": {"login": login.lower()}},
                    )
                    if resp.status_code != 200:
                        continue
                    user = (resp.json().get("data") or {}).get("user")
                    if not user or not user.get("stream"):
                        continue
                    st = user["stream"]
                    started_raw = st.get("createdAt")
                    started_at = (
                        datetime.fromisoformat(started_raw.replace("Z", "+00:00"))
                        if started_raw
                        else None
                    )
                    l_low = (user.get("login") or login).lower()
                    result[l_low] = TwitchStreamInfo(
                        stream_id=str(st.get("id") or ""),
                        user_id=str(user.get("id") or ""),
                        user_login=l_low,
                        user_name=user.get("displayName") or l_low,
                        game_name=(st.get("game") or {}).get("name") or "",
                        title=st.get("title") or "",
                        viewer_count=int(st.get("viewersCount") or 0),
                        started_at=started_at,
                    )
        except Exception as exc:
            logger.debug("Public GQL stream check failed: %s", exc)
        return result
