import { useEffect, useRef, useState } from 'react'
import {
  Archive,
  Check,
  Download,
  Loader2,
  Monitor,
  Scissors,
  Smartphone,
  Sparkles,
  Star,
  Trash2,
  X,
} from 'lucide-react'
import type { AnalysisJob, Clip, ClipStatus } from '../types'
import { api, formatBytes, formatPreciseTime } from '../api/client'
import { CategoryBadge, JobStatusBadge, ScoreBadge, SourceBadge } from './StatusBadge'

interface ClipPlayerModalProps {
  clip: Clip
  onClose: () => void
  onClipUpdated: (updated: Clip) => void
  onClipDeleted: (clipId: string) => void
}

export function ClipPlayerModal({
  clip: initialClip,
  onClose,
  onClipUpdated,
  onClipDeleted,
}: ClipPlayerModalProps) {
  const [clip, setClip] = useState<Clip>(initialClip)
  const [variant, setVariant] = useState<'horizontal' | 'vertical'>('horizontal')
  const [titleInput, setTitleInput] = useState(initialClip.title)
  const [savingTitle, setSavingTitle] = useState(false)

  // Таймлайн подрезки
  const videoRef = useRef<HTMLVideoElement | null>(null)
  const [currentTime, setCurrentTime] = useState(0)
  const [trimStart, setTrimStart] = useState(0)
  const [trimEnd, setTrimEnd] = useState(Math.max(3, initialClip.duration_sec))

  // 9:16 опции
  const [cropMode, setCropMode] = useState<'center_blur' | 'center_crop'>('center_blur')
  const [burnSubtitles, setBurnSubtitles] = useState(true)

  // Статус фоновых задач (подрезка / 9:16)
  const [activeJob, setActiveJob] = useState<AnalysisJob | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [successMsg, setSuccessMsg] = useState<string | null>(null)

  useEffect(() => {
    setClip(initialClip)
    setTitleInput(initialClip.title)
    setTrimStart(0)
    setTrimEnd(Math.max(3, Number(initialClip.duration_sec.toFixed(1))))
    if (!initialClip.has_vertical && variant === 'vertical') {
      setVariant('horizontal')
    }
  }, [initialClip])

  // Поллинг фоновой задачи рендера внутри модалки
  useEffect(() => {
    if (!activeJob || (activeJob.status !== 'queued' && activeJob.status !== 'running')) {
      return
    }
    const timer = setInterval(async () => {
      try {
        const jobs = await api.getJobs()
        const found = jobs.find((j) => j.id === activeJob.id)
        if (!found) return
        setActiveJob(found)
        if (found.status === 'completed') {
          const fresh = await api.getClip(clip.id)
          setClip(fresh)
          setTrimStart(0)
          setTrimEnd(Math.max(3, Number(fresh.duration_sec.toFixed(1))))
          onClipUpdated(fresh)
          if (found.job_type === 'vertical_export' && fresh.has_vertical) {
            setVariant('vertical')
            setSuccessMsg('Вертикальный формат 9:16 готов!')
          } else {
            setSuccessMsg('Клип перерендерен с новыми границами!')
          }
        } else if (found.status === 'failed') {
          setErrorMsg(found.error_message || 'Ошибка фонового рендера.')
        }
      } catch {
        // ignore transient poll errors
      }
    }, 1200)
    return () => clearInterval(timer)
  }, [activeJob, clip.id, onClipUpdated])

  const videoSrc =
    variant === 'vertical' && clip.vertical_stream_url
      ? `${clip.vertical_stream_url}&v=${encodeURIComponent(clip.updated_at)}`
      : `${clip.stream_url}?v=${encodeURIComponent(clip.updated_at)}`

  const handleSaveTitle = async () => {
    if (!titleInput.trim() || titleInput.trim() === clip.title) return
    setSavingTitle(true)
    setErrorMsg(null)
    try {
      const updated = await api.updateClip(clip.id, { title: titleInput.trim() })
      setClip(updated)
      onClipUpdated(updated)
      setSuccessMsg('Название сохранено.')
    } catch (e) {
      setErrorMsg((e as Error).message)
    } finally {
      setSavingTitle(false)
    }
  }

  const handleSetStatus = async (status: ClipStatus) => {
    setErrorMsg(null)
    try {
      const updated = await api.updateClip(clip.id, { status })
      setClip(updated)
      onClipUpdated(updated)
    } catch (e) {
      setErrorMsg((e as Error).message)
    }
  }

  const handleStartTrim = async () => {
    if (trimEnd - trimStart < 3.0) {
      setErrorMsg('Минимальная длина после подрезки — 3 секунды.')
      return
    }
    setErrorMsg(null)
    setSuccessMsg(null)
    try {
      const job = await api.trimClip(clip.id, trimStart, trimEnd)
      setActiveJob(job)
    } catch (e) {
      setErrorMsg((e as Error).message)
    }
  }

  const handleRenderVertical = async () => {
    setErrorMsg(null)
    setSuccessMsg(null)
    try {
      const job = await api.renderVerticalClip(clip.id, burnSubtitles, cropMode)
      setActiveJob(job)
    } catch (e) {
      setErrorMsg((e as Error).message)
    }
  }

  const handleDelete = async () => {
    if (!window.confirm('Удалить клип из внутреннего хранилища? Файл будет стерт с диска.')) return
    try {
      await api.deleteClip(clip.id)
      onClipDeleted(clip.id)
      onClose()
    } catch (e) {
      setErrorMsg((e as Error).message)
    }
  }

  const handlePreviewSelection = () => {
    const v = videoRef.current
    if (!v) return
    v.currentTime = trimStart
    void v.play()
  }

  const duration = Math.max(3, clip.duration_sec)
  const leftPct = Math.min(100, (trimStart / duration) * 100)
  const widthPct = Math.max(0, Math.min(100 - leftPct, ((trimEnd - trimStart) / duration) * 100))
  const playheadPct = Math.min(100, (currentTime / duration) * 100)
  const jobBusy = activeJob?.status === 'queued' || activeJob?.status === 'running'

  return (
    <div
      className="fixed inset-0 z-50 bg-black/80 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6 overflow-y-auto"
      onClick={onClose}
    >
      <div
        className="w-full max-w-6xl rounded-2xl bg-surface-900 border border-surface-700 shadow-2xl overflow-hidden my-auto"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Top Modal Header */}
        <div className="px-5 py-3.5 border-b border-surface-700/70 flex items-center justify-between gap-4 bg-surface-850">
          <div className="flex items-center gap-2.5 min-w-0">
            <SourceBadge source={clip.source_type} />
            <CategoryBadge category={clip.category} />
            <ScoreBadge score={clip.ai_score} />
            <span className="text-sm font-semibold text-zinc-200 truncate">
              {clip.streamer_name}
            </span>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg text-zinc-400 hover:text-white hover:bg-surface-700"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-12">
          {/* Left: Video Player + Trim Timeline + 9:16 Controls */}
          <div className="lg:col-span-7 p-4 sm:p-5 space-y-4 border-b lg:border-b-0 lg:border-r border-surface-700/60">
            {/* Aspect Switcher */}
            <div className="flex items-center justify-between gap-2">
              <div className="inline-flex rounded-xl bg-surface-850 p-1 border border-surface-700">
                <button
                  type="button"
                  onClick={() => setVariant('horizontal')}
                  className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-xs font-medium ${
                    variant === 'horizontal'
                      ? 'bg-twitch-500 text-white'
                      : 'text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  <Monitor className="w-3.5 h-3.5" />
                  16:9 Оригинал
                </button>
                <button
                  type="button"
                  disabled={!clip.has_vertical}
                  onClick={() => setVariant('vertical')}
                  className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-lg text-xs font-medium ${
                    variant === 'vertical'
                      ? 'bg-twitch-500 text-white'
                      : clip.has_vertical
                      ? 'text-zinc-400 hover:text-zinc-200'
                      : 'text-zinc-600 cursor-not-allowed'
                  }`}
                >
                  <Smartphone className="w-3.5 h-3.5" />
                  9:16 Вертикальный {clip.has_vertical ? '' : '(не создан)'}
                </button>
              </div>

              <span className="text-xs text-zinc-400 font-mono">
                {formatPreciseTime(currentTime)} / {formatPreciseTime(duration)}
              </span>
            </div>

            {/* Video Container */}
            <div className="rounded-xl bg-black border border-surface-700/70 overflow-hidden flex items-center justify-center max-h-[430px]">
              <video
                ref={videoRef}
                key={videoSrc}
                src={videoSrc}
                controls
                playsInline
                onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                className={
                  variant === 'vertical'
                    ? 'h-[410px] w-auto max-w-full object-contain'
                    : 'w-full max-h-[410px] object-contain'
                }
              />
            </div>

            {/* Interactive Trim Timeline */}
            {variant === 'horizontal' && (
              <div className="rounded-xl bg-surface-850 border border-surface-700/70 p-3.5 space-y-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-zinc-200 flex items-center gap-1.5">
                    <Scissors className="w-3.5 h-3.5 text-twitch-400" />
                    Подрезка границ клипа
                  </span>
                  <span className="text-zinc-400 font-mono">
                    Выбрано: {formatPreciseTime(trimStart)} — {formatPreciseTime(trimEnd)} (
                    {(trimEnd - trimStart).toFixed(1)}с)
                  </span>
                </div>

                {/* Visual Timeline Bar */}
                <div className="relative h-7 rounded-lg bg-surface-950 border border-surface-700 overflow-hidden">
                  <div
                    className="absolute top-0 bottom-0 bg-twitch-500/30 border-x-2 border-twitch-400"
                    style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  />
                  <div
                    className="absolute top-0 bottom-0 w-0.5 bg-white/90"
                    style={{ left: `${playheadPct}%` }}
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs text-zinc-400">
                      <span>Начало: {trimStart.toFixed(1)}с</span>
                      <div className="flex gap-1">
                        <button
                          type="button"
                          onClick={() => setTrimStart(Math.max(0, Number((trimStart - 1).toFixed(1))))}
                          className="px-1.5 py-0.5 rounded bg-surface-800 hover:bg-surface-700 text-zinc-200"
                        >
                          -1с
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setTrimStart(
                              Math.min(trimEnd - 3, Number((trimStart + 1).toFixed(1)))
                            )
                          }
                          className="px-1.5 py-0.5 rounded bg-surface-800 hover:bg-surface-700 text-zinc-200"
                        >
                          +1с
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setTrimStart(Math.min(trimEnd - 3, Number(currentTime.toFixed(1))))
                          }
                          className="px-1.5 py-0.5 rounded bg-surface-800 hover:bg-surface-700 text-twitch-400"
                        >
                          С плеера
                        </button>
                      </div>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={Math.max(0, trimEnd - 3)}
                      step={0.1}
                      value={trimStart}
                      onChange={(e) => setTrimStart(Number(e.target.value))}
                      className="w-full accent-twitch-500"
                    />
                  </div>

                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between text-xs text-zinc-400">
                      <span>Конец: {trimEnd.toFixed(1)}с</span>
                      <div className="flex gap-1">
                        <button
                          type="button"
                          onClick={() =>
                            setTrimEnd(Math.max(trimStart + 3, Number((trimEnd - 1).toFixed(1))))
                          }
                          className="px-1.5 py-0.5 rounded bg-surface-800 hover:bg-surface-700 text-zinc-200"
                        >
                          -1с
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setTrimEnd(Math.min(duration, Number((trimEnd + 1).toFixed(1))))
                          }
                          className="px-1.5 py-0.5 rounded bg-surface-800 hover:bg-surface-700 text-zinc-200"
                        >
                          +1с
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setTrimEnd(Math.max(trimStart + 3, Number(currentTime.toFixed(1))))
                          }
                          className="px-1.5 py-0.5 rounded bg-surface-800 hover:bg-surface-700 text-twitch-400"
                        >
                          С плеера
                        </button>
                      </div>
                    </div>
                    <input
                      type="range"
                      min={Math.min(duration, trimStart + 3)}
                      max={duration}
                      step={0.1}
                      value={trimEnd}
                      onChange={(e) => setTrimEnd(Number(e.target.value))}
                      className="w-full accent-twitch-500"
                    />
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                  <button
                    type="button"
                    onClick={handlePreviewSelection}
                    className="px-3 py-1.5 rounded-lg bg-surface-800 hover:bg-surface-700 border border-surface-600 text-xs font-medium text-zinc-200"
                  >
                    Проверить с {trimStart.toFixed(1)}с
                  </button>

                  <button
                    type="button"
                    disabled={jobBusy}
                    onClick={handleStartTrim}
                    className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-twitch-600 hover:bg-twitch-500 disabled:opacity-50 text-white text-xs font-semibold"
                  >
                    {jobBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Scissors className="w-3.5 h-3.5" />}
                    Обрезать и перерендерить
                  </button>
                </div>
              </div>
            )}

            {/* Vertical 9:16 Export Card */}
            <div className="rounded-xl bg-surface-850 border border-surface-700/70 p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div className="space-y-2">
                <div className="text-xs font-semibold text-zinc-200 flex items-center gap-1.5">
                  <Smartphone className="w-3.5 h-3.5 text-emerald-400" />
                  Конвертация в Shorts / Reels / TikTok (9:16)
                </div>
                <div className="flex flex-wrap items-center gap-3 text-xs text-zinc-300">
                  <select
                    value={cropMode}
                    onChange={(e) => setCropMode(e.target.value as 'center_blur' | 'center_crop')}
                    className="px-2.5 py-1 rounded-lg bg-surface-900 border border-surface-700 text-xs"
                  >
                    <option value="center_blur">Размытый фон 9:16 (рекомендуется)</option>
                    <option value="center_crop">Жесткий центр-кроп 9:16</option>
                  </select>
                  <label className="inline-flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={burnSubtitles}
                      onChange={(e) => setBurnSubtitles(e.target.checked)}
                      className="rounded accent-twitch-500"
                    />
                    Наложить субтитры
                  </label>
                </div>
              </div>

              <button
                type="button"
                disabled={jobBusy}
                onClick={handleRenderVertical}
                className="shrink-0 inline-flex items-center justify-center gap-1.5 px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white text-xs font-semibold"
              >
                {jobBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                {clip.has_vertical ? 'Пересоздать 9:16' : 'Создать 9:16'}
              </button>
            </div>

            {activeJob && (
              <div className="flex items-center justify-between px-3 py-2 rounded-lg bg-surface-850 border border-surface-700 text-xs">
                <span className="text-zinc-300">{activeJob.label}</span>
                <JobStatusBadge status={activeJob.status} stage={activeJob.stage} />
              </div>
            )}
            {errorMsg && (
              <div className="px-3 py-2 rounded-lg bg-red-500/15 border border-red-500/35 text-red-300 text-xs">
                {errorMsg}
              </div>
            )}
            {successMsg && (
              <div className="px-3 py-2 rounded-lg bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 text-xs">
                {successMsg}
              </div>
            )}
          </div>

          {/* Right: AI Context, Transcript & Download Actions */}
          <div className="lg:col-span-5 p-4 sm:p-5 flex flex-col gap-4">
            {/* Editable Title */}
            <div className="space-y-1.5">
              <label className="text-[11px] uppercase tracking-wider text-zinc-400 font-semibold">
                Заголовок клипа
              </label>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={titleInput}
                  onChange={(e) => setTitleInput(e.target.value)}
                  className="flex-1 px-3 py-2 rounded-lg bg-surface-850 border border-surface-700 text-sm text-white focus:outline-none focus:border-twitch-500"
                />
                <button
                  type="button"
                  disabled={savingTitle || titleInput.trim() === clip.title}
                  onClick={handleSaveTitle}
                  className="px-3 py-2 rounded-lg bg-surface-800 hover:bg-surface-700 disabled:opacity-40 border border-surface-600 text-zinc-200"
                  title="Сохранить заголовок"
                >
                  <Check className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* Status Switcher */}
            <div className="flex items-center gap-2">
              {(
                [
                  { id: 'new', label: 'Новый', icon: Sparkles },
                  { id: 'favorite', label: 'Избранное', icon: Star },
                  { id: 'archived', label: 'Архив', icon: Archive },
                ] as const
              ).map((item) => {
                const Icon = item.icon
                const active = clip.status === item.id
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => handleSetStatus(item.id)}
                    className={`flex-1 inline-flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
                      active
                        ? 'bg-twitch-500/20 border-twitch-500/50 text-white'
                        : 'bg-surface-850 border-surface-700 text-zinc-400 hover:text-zinc-200'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" />
                    {item.label}
                  </button>
                )
              })}
            </div>

            {/* Why AI picked this */}
            <div className="rounded-xl bg-surface-850 border border-surface-700/70 p-3.5 space-y-2">
              <div className="text-xs font-semibold text-twitch-400">Почему ИИ выбрал этот момент</div>
              <p className="text-sm text-zinc-200 leading-relaxed">{clip.reason}</p>

              {/* Subscores */}
              <div className="grid grid-cols-3 gap-2 pt-2 border-t border-surface-700/60 text-xs">
                <div>
                  <div className="text-zinc-400">Смысл LLM</div>
                  <div className="font-bold text-zinc-100">{clip.llm_score}/100</div>
                </div>
                <div>
                  <div className="text-zinc-400">Чат ({clip.peak_chat_rate.toFixed(1)}/с)</div>
                  <div className="font-bold text-zinc-100">{clip.chat_score}/100</div>
                </div>
                <div>
                  <div className="text-zinc-400">Аудио ({clip.peak_audio_rms.toFixed(0)} dB)</div>
                  <div className="font-bold text-zinc-100">{clip.audio_score}/100</div>
                </div>
              </div>
            </div>

            {/* Transcript Excerpt */}
            <div className="flex-1 min-h-[140px] flex flex-col rounded-xl bg-surface-850 border border-surface-700/70 p-3.5">
              <div className="text-xs font-semibold text-zinc-300 mb-2">Расшифровка диалога</div>
              <div className="flex-1 max-h-48 overflow-y-auto text-xs text-zinc-300 whitespace-pre-line leading-relaxed pr-1">
                {clip.transcript_excerpt || 'Расшифровка речи отсутствует.'}
              </div>
            </div>

            {/* Explicit Download & Delete Actions */}
            <div className="pt-2 border-t border-surface-700/60 space-y-2">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => api.triggerSingleDownload(clip.id, 'horizontal')}
                  className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-twitch-600 hover:bg-twitch-500 text-white text-sm font-semibold shadow-lg shadow-twitch-600/20"
                >
                  <Download className="w-4 h-4" />
                  Скачать 16:9 ({formatBytes(clip.file_size_bytes)})
                </button>

                <button
                  type="button"
                  disabled={!clip.has_vertical}
                  onClick={() => api.triggerSingleDownload(clip.id, 'vertical')}
                  className="inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:bg-surface-800 disabled:text-zinc-500 text-white text-sm font-semibold"
                >
                  <Smartphone className="w-4 h-4" />
                  {clip.has_vertical
                    ? `Скачать 9:16 (${formatBytes(clip.vertical_size_bytes)})`
                    : '9:16 не создан'}
                </button>
              </div>

              <button
                type="button"
                onClick={handleDelete}
                className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl bg-surface-850 hover:bg-red-500/15 border border-surface-700 hover:border-red-500/40 text-xs text-zinc-400 hover:text-red-300 transition-colors"
              >
                <Trash2 className="w-3.5 h-3.5" />
                Удалить клип из внутреннего хранилища
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
