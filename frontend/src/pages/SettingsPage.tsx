import { useEffect, useState } from 'react'
import { CheckCircle2, Cpu, HardDrive, KeyRound, Loader2, Palette, Save, Settings as SettingsIcon, Sparkles } from 'lucide-react'
import type { AppSettings, ClipCategory, LLMProvider } from '../types'
import { api } from '../api/client'
import {
  ACCENT_PRESETS,
  SURFACE_PRESETS,
  getThemePreferences,
  saveAndApplyThemePreferences,
  type AccentPreset,
  type SurfacePreset,
  type ThemePreferences,
} from '../utils/theme'

const CATEGORY_OPTIONS: { id: ClipCategory; label: string }[] = [
  { id: 'debate', label: 'Спор / Дебаты' },
  { id: 'situation', label: 'Интересная ситуация' },
  { id: 'humor', label: 'Юмор / Рофл' },
  { id: 'highlight', label: 'Хайлайт / Эмоции' },
]

const PROVIDER_DEFAULTS: Record<LLMProvider, { model: string; placeholderUrl: string }> = {
  openai: { model: 'gpt-4o-mini', placeholderUrl: 'https://api.openai.com/v1' },
  gemini: { model: 'gemini-3.5-flash-lite', placeholderUrl: 'https://generativelanguage.googleapis.com/v1beta' },
  anthropic: { model: 'claude-3-5-haiku-latest', placeholderUrl: 'https://api.anthropic.com/v1' },
  ollama: { model: 'qwen2.5:14b', placeholderUrl: 'http://localhost:11434' },
}

export function SettingsPage({
  onSaved,
  onThemeChange,
}: {
  onSaved?: () => void
  onThemeChange?: (prefs: ThemePreferences) => void
}) {
  const [settings, setSettings] = useState<AppSettings | null>(null)
  const [twitchClientId, setTwitchClientId] = useState('')
  const [twitchClientSecret, setTwitchClientSecret] = useState('')

  const [llmProvider, setLlmProvider] = useState<LLMProvider>('openai')
  const [llmApiKey, setLlmApiKey] = useState('')
  const [llmModel, setLlmModel] = useState('gpt-4o-mini')
  const [llmBaseUrl, setLlmBaseUrl] = useState('')

  const [whisperModel, setWhisperModel] = useState('small')
  const [whisperDevice, setWhisperDevice] = useState('auto')

  const [minAiScore, setMinAiScore] = useState(65)
  const [preferredCats, setPreferredCats] = useState<ClipCategory[]>([
    'debate',
    'situation',
    'humor',
    'highlight',
  ])
  const [categoryWeights, setCategoryWeights] = useState<Record<string, number>>({
    debate: 1.15,
    situation: 1.1,
    humor: 1.0,
    highlight: 1.0,
  })
  const [minDur, setMinDur] = useState(20)
  const [maxDur, setMaxDur] = useState(90)
  const [preRoll, setPreRoll] = useState(4)

  const [ringMinutes, setRingMinutes] = useState(15)
  const [pollInterval, setPollInterval] = useState(30)
  const [storageLimitGb, setStorageLimitGb] = useState(20)
  const [cleanupDays, setCleanupDays] = useState(14)
  const [cleanupEnabled, setCleanupEnabled] = useState(true)

  const [saving, setSaving] = useState(false)
  const [testingTwitch, setTestingTwitch] = useState(false)
  const [testingLLM, setTestingLLM] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [notice, setNotice] = useState<{ type: 'ok' | 'err'; text: string } | null>(null)
  const [themePrefs, setThemePrefs] = useState<ThemePreferences>(() => getThemePreferences())

  const updateTheme = (patch: Partial<ThemePreferences>) => {
    const next = { ...themePrefs, ...patch }
    setThemePrefs(next)
    saveAndApplyThemePreferences(next)
    onThemeChange?.(next)
  }

  useEffect(() => {
    api.getSettings().then((s) => {
      setSettings(s)
      setTwitchClientId(s.twitch_client_id)
      setLlmProvider(s.llm_provider)
      setLlmModel(s.llm_model)
      setLlmBaseUrl(s.llm_base_url)
      setWhisperModel(s.whisper_model)
      setWhisperDevice(s.whisper_device)
      setMinAiScore(s.min_ai_score)
      setPreferredCats(s.preferred_categories)
      setCategoryWeights(s.category_weights)
      setMinDur(s.min_clip_duration_sec)
      setMaxDur(s.max_clip_duration_sec)
      setPreRoll(s.context_pre_roll_sec)
      setRingMinutes(s.ring_buffer_minutes)
      setPollInterval(s.live_poll_interval_sec)
      setStorageLimitGb(s.storage_limit_gb)
      setCleanupDays(s.auto_cleanup_days)
      setCleanupEnabled(s.auto_cleanup_enabled)
    })
  }, [])

  const toggleCategory = (cat: ClipCategory) => {
    setPreferredCats((prev) =>
      prev.includes(cat) ? prev.filter((c) => c !== cat) : [...prev, cat]
    )
  }

  const handleSave = async () => {
    setSaving(true)
    setNotice(null)
    try {
      const payload: Record<string, unknown> = {
        twitch_client_id: twitchClientId,
        llm_provider: llmProvider,
        llm_model: llmModel,
        llm_base_url: llmBaseUrl,
        whisper_model: whisperModel,
        whisper_device: whisperDevice,
        min_ai_score: minAiScore,
        preferred_categories: preferredCats,
        category_weights: categoryWeights,
        min_clip_duration_sec: minDur,
        max_clip_duration_sec: maxDur,
        context_pre_roll_sec: preRoll,
        ring_buffer_minutes: ringMinutes,
        live_poll_interval_sec: pollInterval,
        storage_limit_gb: storageLimitGb,
        auto_cleanup_days: cleanupDays,
        auto_cleanup_enabled: cleanupEnabled,
      }
      if (twitchClientSecret.trim()) payload.twitch_client_secret = twitchClientSecret.trim()
      if (llmApiKey.trim()) payload.llm_api_key = llmApiKey.trim()

      const updated = await api.updateSettings(payload)
      setSettings(updated)
      setTwitchClientSecret('')
      setLlmApiKey('')
      setNotice({ type: 'ok', text: 'Настройки сохранены.' })
      onSaved?.()
    } catch (e) {
      setNotice({ type: 'err', text: (e as Error).message })
    } finally {
      setSaving(false)
    }
  }

  const handleTestTwitch = async () => {
    setTestingTwitch(true)
    setNotice(null)
    try {
      const res = await api.testTwitch(
        twitchClientId || undefined,
        twitchClientSecret || undefined
      )
      setNotice({ type: 'ok', text: res.message })
    } catch (e) {
      setNotice({ type: 'err', text: (e as Error).message })
    } finally {
      setTestingTwitch(false)
    }
  }

  const handleTestLLM = async () => {
    setTestingLLM(true)
    setNotice(null)
    try {
      const res = await api.testLLM({
        llm_provider: llmProvider,
        llm_api_key: llmApiKey || undefined,
        llm_model: llmModel,
        llm_base_url: llmBaseUrl,
      })
      setNotice({ type: 'ok', text: res.message })
    } catch (e) {
      setNotice({ type: 'err', text: (e as Error).message })
    } finally {
      setTestingLLM(false)
    }
  }

  if (!settings) {
    return <div className="py-16 text-center text-zinc-400">Загрузка настроек...</div>
  }

  return (
    <div className="space-y-6 max-w-4xl">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2.5">
            <SettingsIcon className="w-6 h-6 text-twitch-400" />
            Настройки системы
          </h1>
          <p className="text-sm text-zinc-400 mt-0.5">
            API-ключи Twitch и LLM, порог отбора ИИ, приоритеты категорий и лимиты внутреннего хранилища.
          </p>
        </div>

        <button
          type="button"
          disabled={saving}
          onClick={() => void handleSave()}
          className="self-start inline-flex items-center gap-2 px-5 py-2.5 rounded-xl bg-twitch-600 hover:bg-twitch-500 disabled:opacity-50 text-white text-sm font-semibold shadow-lg shadow-twitch-600/20"
        >
          {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Save className="w-4 h-4" />}
          Сохранить настройки
        </button>
      </div>

      {notice && (
        <div
          className={`p-3.5 rounded-xl border text-sm flex items-center gap-2 ${
            notice.type === 'ok'
              ? 'bg-emerald-500/15 border-emerald-500/35 text-emerald-300'
              : 'bg-red-500/15 border-red-500/35 text-red-300'
          }`}
        >
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          {notice.text}
        </div>
      )}

      {/* Оформление и кастомизация */}
      <section className="rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-base font-semibold flex items-center gap-2">
            <Palette className="w-4 h-4 text-twitch-400" />
            Оформление и кастомизация
          </h2>
          <span className="text-xs text-zinc-400">Сохраняется автоматически</span>
        </div>

        {/* Темы фона */}
        <div className="space-y-2.5">
          <div className="text-xs font-medium text-zinc-300">Тема интерфейса</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
            {(Object.keys(SURFACE_PRESETS) as SurfacePreset[]).map((key) => {
              const item = SURFACE_PRESETS[key]
              const active = themePrefs.surface === key
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => updateTheme({ surface: key })}
                  className={`text-left px-3.5 py-2.5 border flex items-center gap-3 ${
                    active
                      ? 'border-twitch-500 bg-twitch-500/15 text-zinc-100'
                      : 'border-surface-700 bg-surface-850 text-zinc-300 hover:border-surface-700/90'
                  }`}
                >
                  <span
                    className="w-6 h-6 rounded-full shrink-0 border border-black/20 shadow-inner"
                    style={{ backgroundColor: item.previewHex }}
                  />
                  <span className="min-w-0">
                    <span className="block text-xs font-semibold truncate">{item.label}</span>
                    <span className="block text-[11px] text-zinc-400 truncate">{item.desc}</span>
                  </span>
                </button>
              )
            })}
          </div>
        </div>

        {/* Акцентный цвет + произвольный выбор цвета */}
        <div className="space-y-2.5">
          <div className="text-xs font-medium text-zinc-300">Цвет кнопок и акцентов</div>
          <div className="flex flex-wrap items-center gap-2">
            {(Object.keys(ACCENT_PRESETS) as Array<Exclude<AccentPreset, 'custom'>>).map((key) => {
              const item = ACCENT_PRESETS[key]
              const active = themePrefs.accent === key
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => updateTheme({ accent: key })}
                  className={`inline-flex items-center gap-2 px-3.5 py-1.5 text-xs font-medium border ${
                    active
                      ? 'border-twitch-400 bg-twitch-500/20 text-zinc-100'
                      : 'border-surface-700 bg-surface-850 text-zinc-300'
                  }`}
                >
                  <span
                    className="w-3 h-3 rounded-full shrink-0"
                    style={{ backgroundColor: item.hex }}
                  />
                  {item.label}
                </button>
              )
            })}

            <label
              className={`inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full text-xs font-medium border cursor-pointer ${
                themePrefs.accent === 'custom'
                  ? 'border-twitch-400 bg-twitch-500/20 text-zinc-100'
                  : 'border-surface-700 bg-surface-850 text-zinc-300'
              }`}
              title="Выбрать произвольный оттенок"
            >
              <input
                type="color"
                value={themePrefs.customAccentHex}
                onChange={(e) =>
                  updateTheme({ accent: 'custom', customAccentHex: e.target.value })
                }
                className="w-4 h-4 rounded-full border-0 bg-transparent p-0 cursor-pointer"
              />
              Свой цвет ({themePrefs.customAccentHex})
            </label>
          </div>
        </div>

        {/* Эффекты и плотность */}
        <div className="flex flex-wrap items-center gap-6 pt-1">
          <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
            <input
              type="checkbox"
              checked={themePrefs.snowEnabled}
              onChange={(e) => updateTheme({ snowEnabled: e.target.checked })}
              className="rounded accent-twitch-500"
            />
            Снег в интерфейсе (зимний эффект)
          </label>

          <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
            <input
              type="checkbox"
              checked={themePrefs.compactGrid}
              onChange={(e) => updateTheme({ compactGrid: e.target.checked })}
              className="rounded accent-twitch-500"
            />
            Компактная сетка нарезок (4 в ряд)
          </label>
        </div>
      </section>

      {/* Нейросеть (LLM) */}
      <section className="rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-base font-semibold flex items-center gap-2">
            <KeyRound className="w-4 h-4 text-twitch-400" />
            Нейросеть (LLM)
          </h2>
          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="px-3 py-1 rounded-full bg-surface-850 border border-surface-700 text-xs text-zinc-400 hover:text-zinc-200"
          >
            {showAdvanced ? 'Скрыть расширенные' : 'Расширенные (Twitch API / URL)'}
          </button>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label className="text-xs text-zinc-400">LLM Провайдер</label>
            <select
              value={llmProvider}
              onChange={(e) => {
                const next = e.target.value as LLMProvider
                setLlmProvider(next)
                setLlmModel(PROVIDER_DEFAULTS[next].model)
              }}
              className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            >
              <option value="openai">OpenAI (или совместимый API)</option>
              <option value="gemini">Google Gemini</option>
              <option value="anthropic">Anthropic Claude</option>
              <option value="ollama">Локальная Ollama (без API-ключа)</option>
            </select>
          </div>

          <div>
            <label className="text-xs text-zinc-400">Модель</label>
            <input
              type="text"
              value={llmModel}
              onChange={(e) => setLlmModel(e.target.value)}
              placeholder={PROVIDER_DEFAULTS[llmProvider].model}
              className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>

          {llmProvider !== 'ollama' && (
            <div className="sm:col-span-2">
              <label className="text-xs text-zinc-400">
                LLM API Key {settings.llm_api_key_masked ? `(${settings.llm_api_key_masked})` : ''}
              </label>
              <input
                type="password"
                value={llmApiKey}
                onChange={(e) => setLlmApiKey(e.target.value)}
                placeholder={settings.has_llm_api_key ? 'Оставьте пустым, чтобы не менять' : 'Вставьте API-ключ'}
                className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
              />
            </div>
          )}
        </div>

        <div>
          <button
            type="button"
            disabled={testingLLM}
            onClick={() => void handleTestLLM()}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-surface-850 hover:bg-surface-800 border border-surface-700 text-xs text-zinc-200"
          >
            {testingLLM && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            Проверить ответ LLM
          </button>
        </div>

        {showAdvanced && (
          <div className="pt-4 border-t border-surface-700/60 space-y-4">
            <div>
              <label className="text-xs text-zinc-400">Custom Base URL (для Ollama / прокси)</label>
              <input
                type="text"
                value={llmBaseUrl}
                onChange={(e) => setLlmBaseUrl(e.target.value)}
                placeholder={PROVIDER_DEFAULTS[llmProvider].placeholderUrl}
                className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
              />
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div>
                <label className="text-xs text-zinc-400">Twitch Client ID (опционально)</label>
                <input
                  type="text"
                  value={twitchClientId}
                  onChange={(e) => setTwitchClientId(e.target.value)}
                  placeholder="Ваш Twitch App Client ID"
                  className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
                />
              </div>
              <div>
                <label className="text-xs text-zinc-400">
                  Twitch Client Secret {settings.has_twitch_credentials ? `(${settings.twitch_client_secret_masked})` : ''}
                </label>
                <input
                  type="password"
                  value={twitchClientSecret}
                  onChange={(e) => setTwitchClientSecret(e.target.value)}
                  placeholder={settings.has_twitch_credentials ? 'Оставьте пустым, чтобы не менять' : 'Введите Client Secret'}
                  className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
                />
              </div>
            </div>

            <button
              type="button"
              disabled={testingTwitch}
              onClick={() => void handleTestTwitch()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-surface-850 hover:bg-surface-800 border border-surface-700 text-xs text-zinc-200"
            >
              {testingTwitch && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              Проверить подключение к Twitch
            </button>
          </div>
        )}
      </section>

      {/* AI Engine & Whisper */}
      <section className="rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-5">
        <h2 className="text-base font-semibold flex items-center gap-2">
          <Sparkles className="w-4 h-4 text-twitch-400" />
          AI Highlight Engine и Whisper
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div>
            <label className="text-xs text-zinc-400">Модель Faster-Whisper (RU + EN)</label>
            <select
              value={whisperModel}
              onChange={(e) => setWhisperModel(e.target.value)}
              className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            >
              <option value="tiny">tiny (максимальная скорость)</option>
              <option value="base">base</option>
              <option value="small">small (оптимально для CPU/GPU)</option>
              <option value="medium">medium (высокая точность RU)</option>
              <option value="large-v3">large-v3 (макс. качество, нужен GPU)</option>
            </select>
          </div>
          <div>
            <label className="text-xs text-zinc-400">Устройство инференса</label>
            <select
              value={whisperDevice}
              onChange={(e) => setWhisperDevice(e.target.value)}
              className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            >
              <option value="auto">Авто (GPU CUDA если есть, иначе CPU int8)</option>
              <option value="cuda">Только GPU CUDA</option>
              <option value="cpu">Только CPU (int8)</option>
            </select>
          </div>
        </div>

        <div className="space-y-2">
          <div className="flex justify-between text-xs">
            <span className="text-zinc-300">Порог сохранения клипа (минимальный балл ИИ)</span>
            <strong className="text-twitch-400">{minAiScore} / 100</strong>
          </div>
          <input
            type="range"
            min={30}
            max={95}
            step={1}
            value={minAiScore}
            onChange={(e) => setMinAiScore(Number(e.target.value))}
            className="w-full accent-twitch-500"
          />
          <div className="text-[11px] text-zinc-500">
            Чем выше порог, тем меньше нарезок, но выше их качество и виральность.
          </div>
        </div>

        <div className="space-y-2.5">
          <div className="text-xs text-zinc-300 font-medium">
            Отбираемые типы моментов и их приоритетный коэффициент
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            {CATEGORY_OPTIONS.map((cat) => {
              const enabled = preferredCats.includes(cat.id)
              const weight = categoryWeights[cat.id] ?? 1.0
              return (
                <div
                  key={cat.id}
                  className="rounded-xl bg-surface-850 border border-surface-700/70 p-3 flex items-center justify-between gap-2"
                >
                  <label className="inline-flex items-center gap-2 text-xs text-zinc-200 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={enabled}
                      onChange={() => toggleCategory(cat.id)}
                      className="rounded accent-twitch-500"
                    />
                    {cat.label}
                  </label>
                  <input
                    type="number"
                    min={0.5}
                    max={1.5}
                    step={0.05}
                    value={weight}
                    onChange={(e) =>
                      setCategoryWeights((prev) => ({
                        ...prev,
                        [cat.id]: Number(e.target.value),
                      }))
                    }
                    className="w-16 px-2 py-1 rounded-lg bg-surface-900 border border-surface-700 text-xs text-right font-mono"
                    title="Вес приоритета (например 1.15 усиливает споры)"
                  />
                </div>
              )
            })}
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div>
            <label className="text-xs text-zinc-400">Мин. длина клипа (сек)</label>
            <input
              type="number"
              min={5}
              max={120}
              value={minDur}
              onChange={(e) => setMinDur(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
          <div>
            <label className="text-xs text-zinc-400">Макс. длина клипа (сек)</label>
            <input
              type="number"
              min={15}
              max={300}
              value={maxDur}
              onChange={(e) => setMaxDur(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
          <div>
            <label className="text-xs text-zinc-400">Захват контекста до пика (сек)</label>
            <input
              type="number"
              min={0}
              max={15}
              step={0.5}
              value={preRoll}
              onChange={(e) => setPreRoll(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
        </div>
      </section>

      {/* Buffer & Storage Limits */}
      <section className="rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-4">
        <h2 className="text-base font-semibold flex items-center gap-2">
          <HardDrive className="w-4 h-4 text-emerald-400" />
          Live-буфер и лимиты внутреннего хранилища
        </h2>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div>
            <label className="text-xs text-zinc-400">Кольцевой буфер (мин)</label>
            <input
              type="number"
              min={3}
              max={60}
              value={ringMinutes}
              onChange={(e) => setRingMinutes(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
          <div>
            <label className="text-xs text-zinc-400">Опрос эфиров (сек)</label>
            <input
              type="number"
              min={10}
              max={300}
              value={pollInterval}
              onChange={(e) => setPollInterval(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
          <div>
            <label className="text-xs text-zinc-400">Лимит хранилища (ГБ)</label>
            <input
              type="number"
              min={1}
              max={2000}
              step={1}
              value={storageLimitGb}
              onChange={(e) => setStorageLimitGb(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
          <div>
            <label className="text-xs text-zinc-400">Автоочистка новых старше (дн.)</label>
            <input
              type="number"
              min={1}
              max={365}
              value={cleanupDays}
              onChange={(e) => setCleanupDays(Number(e.target.value))}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white"
            />
          </div>
        </div>

        <label className="inline-flex items-center gap-2 text-xs text-zinc-300 cursor-pointer pt-1">
          <input
            type="checkbox"
            checked={cleanupEnabled}
            onChange={(e) => setCleanupEnabled(e.target.checked)}
            className="rounded accent-twitch-500"
          />
          Автоматически удалять старые несохраненные клипы (Избранное и скачанные клипы не удаляются)
        </label>
      </section>

      <div className="text-xs text-zinc-500 flex items-center gap-2">
        <Cpu className="w-3.5 h-3.5" />
        Изменения применяются немедленно ко всем новым задачам и Live-сессиям.
      </div>
    </div>
  )
}
