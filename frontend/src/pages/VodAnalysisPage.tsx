import { useEffect, useState } from 'react'
import { Clock, Film, Loader2, Play, Search } from 'lucide-react'
import type { AnalysisJob, Streamer, VodRecord } from '../types'
import { api, formatDuration, parseTimecodeToSeconds, secondsToHms } from '../api/client'
import { JobStatusBadge } from '../components/StatusBadge'

interface VodAnalysisPageProps {
  initialStreamerId?: number | null
  onJobStarted?: () => void
}

export function VodAnalysisPage({ initialStreamerId, onJobStarted }: VodAnalysisPageProps) {
  const [streamers, setStreamers] = useState<Streamer[]>([])
  const [selectedStreamerId, setSelectedStreamerId] = useState<number | ''>(
    initialStreamerId || ''
  )
  const [vods, setVods] = useState<VodRecord[]>([])
  const [loadingVods, setLoadingVods] = useState(false)

  // Форма запуска анализа VOD
  const [vodUrl, setVodUrl] = useState('')
  const [resolvedVod, setResolvedVod] = useState<VodRecord | null>(null)
  const [resolving, setResolving] = useState(false)
  const [rangeMode, setRangeMode] = useState<'full' | 'custom'>('full')
  const [startHms, setStartHms] = useState('00:00:00')
  const [endHms, setEndHms] = useState('01:00:00')
  const [minScoreOverride, setMinScoreOverride] = useState<string>('')

  const [submitting, setSubmitting] = useState(false)
  const [vodJobs, setVodJobs] = useState<AnalysisJob[]>([])
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [infoMsg, setInfoMsg] = useState<string | null>(null)

  const refreshJobs = async () => {
    try {
      const jobs = await api.getJobs()
      setVodJobs(jobs.filter((j) => j.job_type === 'vod_analysis').slice(0, 15))
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    void api.getStreamers().then(setStreamers).catch(() => {})
    void refreshJobs()
    const t = setInterval(() => void refreshJobs(), 3000)
    return () => clearInterval(t)
  }, [])

  useEffect(() => {
    if (initialStreamerId) {
      setSelectedStreamerId(initialStreamerId)
    }
  }, [initialStreamerId])

  useEffect(() => {
    if (!selectedStreamerId) {
      setVods([])
      return
    }
    setLoadingVods(true)
    setErrorMsg(null)
    api
      .getStreamerVods(Number(selectedStreamerId))
      .then(setVods)
      .catch((e) => setErrorMsg((e as Error).message))
      .finally(() => setLoadingVods(false))
  }, [selectedStreamerId])

  const handleSelectVodFromList = (v: VodRecord) => {
    setVodUrl(v.url)
    setResolvedVod(v)
    if (v.duration_seconds > 0) {
      setEndHms(secondsToHms(v.duration_seconds))
    }
  }

  const handleResolveUrl = async () => {
    if (!vodUrl.trim()) return
    setResolving(true)
    setErrorMsg(null)
    try {
      const info = await api.resolveVodUrl(vodUrl.trim())
      setResolvedVod(info)
      if (info.duration_seconds > 0) {
        setEndHms(secondsToHms(info.duration_seconds))
      }
    } catch (e) {
      setErrorMsg((e as Error).message)
    } finally {
      setResolving(false)
    }
  }

  const handleStartAnalysis = async () => {
    if (!vodUrl.trim()) {
      setErrorMsg('Укажите ссылку на VOD или выберите запись из списка.')
      return
    }
    let startSec: number | null = null
    let endSec: number | null = null
    if (rangeMode === 'custom') {
      startSec = parseTimecodeToSeconds(startHms)
      endSec = parseTimecodeToSeconds(endHms)
      if (startSec === null || endSec === null || endSec <= startSec) {
        setErrorMsg('Проверьте формат диапазона ЧЧ:ММ:СС (конец должен быть больше начала).')
        return
      }
    }

    setSubmitting(true)
    setErrorMsg(null)
    setInfoMsg(null)
    try {
      await api.startVodAnalysis({
        vod_url: vodUrl.trim(),
        range_start_sec: startSec,
        range_end_sec: endSec,
        min_score_override: minScoreOverride ? Number(minScoreOverride) : null,
        streamer_login: resolvedVod?.streamer_login || null,
      })
      setInfoMsg('Задача анализа VOD добавлена в очередь! Найденные клипы появятся во вкладке «Нарезки».')
      await refreshJobs()
      onJobStarted?.()
    } catch (e) {
      setErrorMsg((e as Error).message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2.5">
          <Film className="w-6 h-6 text-twitch-400" />
          Анализ прошедших стримов (VOD)
        </h1>
        <p className="text-sm text-zinc-400 mt-0.5">
          Для экономии трафика бот скачивает только аудио и чат, а видео вырезает точечно для найденных хайлайтов.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        {/* Left: Channel VOD picker */}
        <section className="lg:col-span-6 rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-4">
          <h2 className="text-base font-semibold">1. Выбрать VOD отслеживаемого канала</h2>

          <select
            value={selectedStreamerId}
            onChange={(e) => setSelectedStreamerId(e.target.value ? Number(e.target.value) : '')}
            className="w-full px-3.5 py-2.5 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white focus:outline-none focus:border-twitch-500"
          >
            <option value="">Выберите стримера...</option>
            {streamers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.display_name} (@{s.login})
              </option>
            ))}
          </select>

          {loadingVods ? (
            <div className="py-10 flex items-center justify-center gap-2 text-sm text-zinc-400">
              <Loader2 className="w-4 h-4 animate-spin text-twitch-400" />
              Загрузка истории VOD...
            </div>
          ) : vods.length === 0 ? (
            <div className="text-xs text-zinc-500 py-4">
              Выберите стримера с настроенными Twitch API ключами или вставьте прямую ссылку на VOD справа.
            </div>
          ) : (
            <div className="space-y-2.5 max-h-[380px] overflow-y-auto pr-1">
              {vods.map((v) => {
                const isSelected = vodUrl === v.url
                return (
                  <button
                    key={v.url}
                    type="button"
                    onClick={() => handleSelectVodFromList(v)}
                    className={`w-full text-left rounded-xl p-2.5 border flex items-center gap-3 transition-colors ${
                      isSelected
                        ? 'bg-twitch-500/15 border-twitch-500/50'
                        : 'bg-surface-850 border-surface-700/60 hover:border-surface-500'
                    }`}
                  >
                    {v.thumbnail_url ? (
                      <img
                        src={v.thumbnail_url}
                        alt={v.title}
                        className="w-24 h-14 object-cover rounded-lg shrink-0 bg-surface-800"
                      />
                    ) : (
                      <div className="w-24 h-14 rounded-lg bg-surface-800 shrink-0" />
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="text-xs font-semibold text-zinc-100 line-clamp-2">
                        {v.title}
                      </div>
                      <div className="text-[11px] text-zinc-400 mt-1 flex items-center gap-2">
                        <span>{formatDuration(v.duration_seconds)}</span>
                        {v.published_at && (
                          <span>• {new Date(v.published_at).toLocaleDateString('ru-RU')}</span>
                        )}
                      </div>
                    </div>
                  </button>
                )
              })}
            </div>
          )}
        </section>

        {/* Right: Direct URL & Range Parameters */}
        <section className="lg:col-span-6 rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-4">
          <h2 className="text-base font-semibold">2. Параметры и диапазон анализа</h2>

          <div className="space-y-1.5">
            <label className="text-xs text-zinc-400">Ссылка на запись Twitch VOD</label>
            <div className="flex gap-2">
              <input
                type="text"
                value={vodUrl}
                onChange={(e) => setVodUrl(e.target.value)}
                placeholder="https://www.twitch.tv/videos/1234567890"
                className="flex-1 px-3.5 py-2.5 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white placeholder:text-zinc-500 focus:outline-none focus:border-twitch-500"
              />
              <button
                type="button"
                disabled={resolving || !vodUrl.trim()}
                onClick={() => void handleResolveUrl()}
                className="px-3.5 py-2.5 rounded-xl bg-surface-850 hover:bg-surface-800 border border-surface-700 text-xs font-medium text-zinc-200 shrink-0 inline-flex items-center gap-1.5"
              >
                {resolving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
                Инфо
              </button>
            </div>
          </div>

          {resolvedVod && (
            <div className="rounded-xl bg-surface-850 border border-surface-700/70 p-3 flex items-center gap-3">
              {resolvedVod.thumbnail_url && (
                <img
                  src={resolvedVod.thumbnail_url}
                  alt={resolvedVod.title}
                  className="w-20 h-12 rounded-lg object-cover shrink-0"
                />
              )}
              <div className="min-w-0">
                <div className="text-xs font-semibold text-white truncate">{resolvedVod.title}</div>
                <div className="text-[11px] text-zinc-400 mt-0.5">
                  Канал: {resolvedVod.streamer_login} • Длительность:{' '}
                  {formatDuration(resolvedVod.duration_seconds)}
                </div>
              </div>
            </div>
          )}

          {/* Range Mode */}
          <div className="space-y-2.5">
            <label className="text-xs text-zinc-400 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5 text-twitch-400" />
              Участок трансляции
            </label>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setRangeMode('full')}
                className={`py-2 px-3 rounded-xl text-xs font-semibold border ${
                  rangeMode === 'full'
                    ? 'bg-twitch-500/20 border-twitch-500/50 text-white'
                    : 'bg-surface-850 border-surface-700 text-zinc-400'
                }`}
              >
                Весь стрим целиком
              </button>
              <button
                type="button"
                onClick={() => setRangeMode('custom')}
                className={`py-2 px-3 rounded-xl text-xs font-semibold border ${
                  rangeMode === 'custom'
                    ? 'bg-twitch-500/20 border-twitch-500/50 text-white'
                    : 'bg-surface-850 border-surface-700 text-zinc-400'
                }`}
              >
                Указать таймкоды
              </button>
            </div>

            {rangeMode === 'custom' && (
              <div className="grid grid-cols-2 gap-3 pt-1">
                <div>
                  <label className="text-[11px] text-zinc-400">Начало (ЧЧ:ММ:СС)</label>
                  <input
                    type="text"
                    value={startHms}
                    onChange={(e) => setStartHms(e.target.value)}
                    placeholder="01:00:00"
                    className="mt-1 w-full px-3 py-2 rounded-lg bg-surface-850 border border-surface-700 text-sm font-mono text-white"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-zinc-400">Конец (ЧЧ:ММ:СС)</label>
                  <input
                    type="text"
                    value={endHms}
                    onChange={(e) => setEndHms(e.target.value)}
                    placeholder="03:30:00"
                    className="mt-1 w-full px-3 py-2 rounded-lg bg-surface-850 border border-surface-700 text-sm font-mono text-white"
                  />
                </div>
              </div>
            )}
          </div>

          <div>
            <label className="text-xs text-zinc-400">
              Переопределить мин. балл ИИ (опционально, 0–100)
            </label>
            <input
              type="number"
              min={0}
              max={100}
              value={minScoreOverride}
              onChange={(e) => setMinScoreOverride(e.target.value)}
              placeholder="По умолчанию из Настроек"
              className="mt-1 w-full px-3.5 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white placeholder:text-zinc-500"
            />
          </div>

          {errorMsg && (
            <div className="p-2.5 rounded-xl bg-red-500/15 border border-red-500/35 text-red-300 text-xs">
              {errorMsg}
            </div>
          )}
          {infoMsg && (
            <div className="p-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 text-xs">
              {infoMsg}
            </div>
          )}

          <button
            type="button"
            disabled={submitting || !vodUrl.trim()}
            onClick={() => void handleStartAnalysis()}
            className="w-full inline-flex items-center justify-center gap-2 px-5 py-3 rounded-xl bg-twitch-600 hover:bg-twitch-500 disabled:opacity-50 text-white text-sm font-semibold shadow-lg shadow-twitch-600/20"
          >
            {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4 fill-current" />}
            Запустить AI-анализ VOD
          </button>
        </section>
      </div>

      {/* VOD Jobs Progress List */}
      <section className="rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-3">
        <h2 className="text-base font-semibold">Задачи разбора VOD</h2>
        {vodJobs.length === 0 ? (
          <div className="text-sm text-zinc-400">Пока нет запущенных задач VOD.</div>
        ) : (
          <div className="space-y-2.5">
            {vodJobs.map((job) => (
              <div
                key={job.id}
                className="rounded-xl bg-surface-850 border border-surface-700/70 p-3.5 space-y-2"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="text-sm font-medium text-zinc-100">{job.label}</div>
                  <div className="flex items-center gap-2.5">
                    <span className="text-xs text-zinc-400">
                      Клипов: <strong className="text-white">{job.clips_found}</strong>
                    </span>
                    <JobStatusBadge status={job.status} stage={job.stage} />
                  </div>
                </div>
                {(job.status === 'running' || job.status === 'queued') && (
                  <div className="w-full h-1.5 rounded-full bg-surface-700 overflow-hidden">
                    <div
                      className="h-full bg-twitch-500 transition-all duration-300"
                      style={{ width: `${Math.max(5, job.progress)}%` }}
                    />
                  </div>
                )}
                {job.error_message && (
                  <div className="text-xs text-red-300">{job.error_message}</div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}
