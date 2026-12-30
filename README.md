# ClipForge — Twitch AI Clipper

Автоматический поиск и нарезка лучших моментов со стримов Twitch (в прямом эфире и по записям VOD).

Готовые клипы **не захламляют папку «Загрузки»** — они сохраняются внутри приложения во вкладке **«Нарезки»**, где их можно посмотреть, подрезать, перевести в 9:16 с субтитрами и скачать на ПК только по нажатию кнопки **«Скачать»**.

---

## Запуск в 1 клик (для пользователей)

### Windows
1. Убедитесь, что установлен **Python 3.11+** ([скачать](https://www.python.org/downloads/) — при установке поставьте галочку **Add Python to PATH**) и **FFmpeg** (`winget install Gyan.FFmpeg`).
2. **Дважды кликните по файлу `START.bat`** в папке с программой.
   - При первом запуске скрипт сам установит нужные библиотеки и автоматически откроет браузер на `http://127.0.0.1:8000`.
3. В открывшемся окне перейдите во вкладку **«Настройки»**, вставьте ключи и нажмите **«Сохранить настройки»**.

### macOS / Linux
```bash
chmod +x START.sh
./START.sh
```

### Docker (опционально для сервера)
```bash
cp .env.example .env
docker compose up -d --build
```

---

## Где взять ключи (занимает 2 минуты)

1. **Нейросеть (обязательно — выберите любой вариант):**
   - **Google Gemini (есть бесплатный тариф):** [Google AI Studio](https://aistudio.google.com/apikey) → *Create API Key*.
   - **OpenAI:** [OpenAI Platform](https://platform.openai.com/api-keys).
   - **Ollama (бесплатно и локально без интернета):** установите [Ollama](https://ollama.com/), выполните `ollama pull qwen2.5:14b` и выберите **Ollama** в настройках.
2. **Twitch API (нужен для авто-мониторинга Live и списка VOD канала):**
   - Откройте [Twitch Developer Console](https://dev.twitch.tv/console/apps) → *Register Your Application*.
   - В **OAuth Redirect URLs** укажите `http://localhost:8000`, категория `Application Integration`.
   - Скопируйте **Client ID** и нажмите **New Secret**, чтобы получить **Client Secret**.

---

## Режим разработчика
Для запуска с hot-reload (Vite `:5173` + FastAPI `:8000`):
- Windows: `.\run_local.ps1`
- Linux/macOS: `./run_local.sh`
- Тесты backend: `cd backend && .venv/Scripts/pytest -v`
