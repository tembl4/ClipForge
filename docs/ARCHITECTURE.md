# Twitch AI Clipper — Архитектура системы

## 1. Структура проекта

```text
twitch-clipper/
├── .env.example                     # Шаблон переменных окружения
├── .gitignore
├── docker-compose.yml               # Контейнерный запуск (Backend + Frontend + опционально Postgres)
├── run_local.ps1                    # Локальный запуск одной командой (Windows PowerShell)
├── run_local.sh                     # Локальный запуск одной командой (Linux/macOS)
├── docs/
│   └── ARCHITECTURE.md              # Архитектура, схема БД и поток данных
├── data/                            # Локальное управляемое хранилище (вне Downloads/Desktop)
│   ├── db/
│   │   └── clipper.db               # SQLite база данных (по умолчанию)
│   └── storage/
│       ├── clips/                   # Готовые горизонтальные клипы (.mp4) по стримерам
│       ├── vertical/                # Вертикальные версии 9:16 с опциональными субтитрами
│       ├── thumbnails/              # Превью-кадры (.jpg)
│       ├── ring_buffer/             # Скользящий кольцевой буфер Live-эфиров (TS-сегменты)
│       ├── vod_cache/               # Временные аудио/чат/seek-фрагменты для VOD-анализа
│       └── exports/                 # Временные ZIP-архивы только по кнопке «Скачать»
├── backend/
│   ├── Dockerfile
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                  # FastAPI приложение, lifespan, CORS, роутеры [Шаг 4]
│   │   ├── config.py                # Pydantic Settings + пути управляемого хранилища [Шаг 2]
│   │   ├── db/
│   │   │   ├── __init__.py
│   │   │   ├── database.py          # Async SQLAlchemy Engine, SessionLocal, init_db [Шаг 2]
│   │   │   ├── models.py            # ORM-модели БД [Шаг 2]
│   │   │   └── schemas.py           # Pydantic схемы API и контракты данных [Шаг 2]
│   │   ├── services/
│   │   │   ├── __init__.py
│   │   │   ├── storage.py           # Внутреннее хранилище, квоты, ffprobe, thumbnails, ZIP [Шаг 2]
│   │   │   ├── twitch_api.py        # Twitch Helix OAuth + EventSub/polling + список VOD [Шаг 3]
│   │   │   ├── live_capture.py      # Streamlink + FFmpeg ring-buffer + автоочистка [Шаг 3]
│   │   │   ├── chat_monitor.py      # Twitch IRC WebSocket + сентимент и спайки чата [Шаг 3]
│   │   │   ├── vod_analyzer.py      # yt-dlp аудио/чат + точечный seek-вырез клипов [Шаг 3]
│   │   │   ├── transcriber.py       # Faster-Whisper (CUDA/CPU int8) + word timestamps [Шаг 3]
│   │   │   ├── audio_dynamics.py    # Анализ RMS громкости, смеха/пиков интонации [Шаг 3]
│   │   │   ├── llm_evaluator.py     # Единый коннектор (OpenAI/Gemini/Anthropic/Ollama) [Шаг 3]
│   │   │   ├── highlight_engine.py  # Скользящее окно, дедупликация, Smart Clipping [Шаг 3]
│   │   │   ├── video_editor.py      # FFmpeg подрезка, 9:16 кроп, ASS-субтитры [Шаг 3]
│   │   │   └── job_manager.py       # Асинхронная очередь задач + Live супервизор [Шаг 3-4]
│   │   └── api/
│   │       ├── __init__.py
│   │       ├── dashboard.py         # Статус Live-сессий, очередь задач, место на диске [Шаг 4]
│   │       ├── streamers.py         # CRUD стримеров и переключение авто-мониторинга [Шаг 4]
│   │       ├── vods.py              # Получение VOD канала, запуск разбора диапазона [Шаг 4]
│   │       ├── clips.py             # «Нарезки», HTTP Range-стриминг, trim, 9:16, ZIP [Шаг 4]
│   │       └── settings.py          # Настройки Twitch/LLM, пороги ИИ, лимиты хранилища [Шаг 4]
│   └── tests/
│       └── test_storage_and_db.py   # Юнит-тесты БД и StorageManager [Шаг 2]
└── frontend/
    ├── Dockerfile
    ├── nginx.conf
    ├── index.html
    ├── package.json
    ├── tsconfig.json
    ├── tsconfig.node.json
    ├── vite.config.ts
    ├── tailwind.config.js
    ├── postcss.config.js
    └── src/                         # React + TypeScript Dark UI [Шаг 4]
        ├── main.tsx
        ├── App.tsx
        ├── api/client.ts
        ├── types/index.ts
        ├── components/
        │   ├── Layout.tsx
        │   ├── ClipCard.tsx
        │   ├── ClipPlayerModal.tsx  # Встроенный плеер + таймлайн подрезки +/- сек + 9:16
        │   └── StatusBadge.tsx
        └── pages/
            ├── DashboardPage.tsx    # Вкладка «Мониторинг»
            ├── StreamersPage.tsx    # Вкладка «Стримеры»
            ├── VodAnalysisPage.tsx  # Вкладка «Анализ VOD»
            ├── ClipsLibraryPage.tsx # Вкладка «Нарезки»
            └── SettingsPage.tsx     # Вкладка «Настройки»
```

## 2. Схема базы данных

- `streamers`: отслеживаемые Twitch-каналы (`id`, `login`, `display_name`, `twitch_user_id`, `auto_monitor`, `is_live`, `current_stream_id`, `current_title`, `current_game`, `viewer_count`, `stream_started_at`).
- `vods`: кэшированные записи трансляций (`id`, `streamer_id`, `twitch_vod_id`, `url`, `title`, `streamer_login`, `duration_seconds`, `published_at`).
- `live_sessions`: активные сессии захвата (`id`, `streamer_id`, `status`, `buffer_dir`, `buffer_segments_count`, `buffer_duration_sec`, `buffer_size_bytes`, `chat_connected`, `chat_msg_rate`, `clips_created`).
- `analysis_jobs`: персистентная очередь задач (`id`, `job_type`, `status`, `stage`, `progress`, `streamer_id`, `vod_id`, `clip_id`, `range_start_sec`, `range_end_sec`, `params_json`, `clips_found`, `error_message`).
- `clips`: библиотека созданных нарезок (`id`, `streamer_id`, `job_id`, `source_type` (`LIVE`|`VOD`), `title`, `reason`, `category` (`debate`|`situation`|`humor`|`highlight`), `ai_score`, `llm_score`, `chat_score`, `audio_score`, `transcript_excerpt`, `words_json`, `source_start_sec`, `source_end_sec`, `trim_start_offset`, `trim_end_offset`, `duration_sec`, `file_rel_path`, `thumbnail_rel_path`, `vertical_rel_path`, `file_size_bytes`, `status` (`new`|`favorite`|`archived`), `downloaded_count`).
- `app_settings`: единая таблица конфигурации UI (API-ключи Twitch/LLM, параметры Whisper, минимальный порог баллов, веса категорий, длительность клипа, лимит диска и политика автоочистки).

## 3. Поток данных (Data Flow)

1. **Захват источника:**
   - **Live:** `TwitchAPI` (Helix / EventSub) фиксирует выход стримера в эфир -> `LiveCaptureManager` запускает `Streamlink | FFmpeg -f segment` в `storage/ring_buffer/{session_id}/` (хранятся только последние N минут), параллельно `ChatMonitor` подключается к Twitch IRC WebSocket и складывает сообщения с таймстемпами в скользящее окно.
   - **VOD:** пользователь выбирает VOD или вставляет URL + интервал `[start, end]` -> `VodAnalyzer` скачивает в `storage/vod_cache/{job_id}/` **только аудио** (`.m4a`/`.wav`) и JSON-лог чата (через Twitch GQL / `yt-dlp`).
2. **Мультимодальный анализ (AI Highlight Engine):**
   - `Transcriber` (Faster-Whisper `CUDA`/`CPU int8`) формирует текст и word-level таймкоды.
   - `AudioDynamics` вычисляет профиль громкости (RMS dBFS), пики энергии и смех/резкие перепады по 1-секундным бинам.
   - `ChatAnalyzer` считает скользящий Z-score скорости сообщений и сентимент эмоутов (`KEKW`, `OMEGALUL`, `Pog`, `?`, `!`, споры).
   - `HighlightEngine` нарезает транскрипт окнами (90–120 сек с перекрытием 25 сек), обогащает их метриками чата/аудио и отправляет в `LLMEvaluator` (OpenAI / Gemini / Anthropic / Ollama).
3. **Умная нарезка и сохранение во внутреннее хранилище:**
   - Для кандидатов с `ai_score >= min_ai_score` выполняется дедупликация пересекающихся интервалов и выравнивание границ по паузам между словами (`pre_roll` 3–5 сек до завязки, завершение после паузы).
   - В Live-режиме нужные сегменты ring-buffer склеиваются через FFmpeg concat; в VOD-режиме `yt-dlp --download-sections` / FFmpeg seek скачивает **только** видео выбранного фрагмента.
   - `StorageManager.register_clip_file` переносит готовый `.mp4` в `storage/clips/{login}/{clip_id}.mp4`, генерирует превью в `storage/thumbnails/` и записывает карточку в таблицу `clips`.
4. **Просмотр и экспорт («Нарезки»):**
   - Клипы появляются во вкладке «Нарезки» (`GET /api/clips`), проигрываются через HTTP Range (`GET /api/clips/{id}/stream`), подрезаются (`POST /api/clips/{id}/trim`) или конвертируются в 9:16 (`POST /api/clips/{id}/vertical`).
   - Выгрузка на ПК пользователя происходит **исключительно** при нажатии кнопки «Скачать» (`GET /api/clips/{id}/download` или `POST /api/clips/download-batch` в ZIP).
