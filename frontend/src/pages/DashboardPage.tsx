import { useState } from 'react'
import {
  Activity,
  Cpu,
  HardDrive,
  MessageSquare,
  Radio,
  RefreshCw,
  Trash2,
  XCircle,
} from 'lucide-react'
import type { DashboardOverview } from '../types'
import { api, formatBytes, formatDuration } from '../api/client'
import { JobStatusBadge } from '../components/StatusBadge'

interface DashboardPageProps {
  overview: DashboardOverview | null
  onRefresh: () => Promise<void>
}

export function DashboardPage({ overview, onRefresh }: DashboardPageProps) {
  const [cleaning, setCleaning] = useState(false)
  const [cleanupNotice, setCleanupNotice] = useState<string | null>(null)

  const handleCleanup = async () => {
    setCleaning(true)
    setCleanupNotice(null)
    try {
      const res = await api.runStorageCleanup()
      setCleanupNotice(`Очистка завершена. Удалено просроченных несохраненных клипов: ${res.deleted_clips}.`)
      await onRefresh()
    } catch (e) {
      setCleanupNotice((e as Error).message)
    } finally {
      setCleaning(false)
    }
  }

  const handleCancelJob = async (jobId: string) => {
    try {
      await api.cancelJob(jobId)
      await onRefresh()
    } catch {
      // ignore
    }
  }

  if (!overview) {
    return (
      <div className="py-16 text-center text-zinc-400">Загрузка телеметрии системы...</div>
    )
  }

  const st = overview.storage

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2.5">
            <Activity className="w-6 h-6 text-twitch-400" />
            Мониторинг системы
          </h1>
          <p className="text-sm text-zinc-400 mt-0.5">
            Активные Live-буферы, очередь AI-обработки и квота внутреннего хранилища.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void onRefresh()}
          className="self-start inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-surface-850 hover:bg-surface-800 border border-surface-700 text-sm text-zinc-200"
        >
          <RefreshCw className="w-4 h-4" />
          Обновить
        </button>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-4">
          <div className="text-xs text-zinc-400">Каналы в эфире</div>
          <div className="text-2xl font-bold mt-1 flex items-center gap-2">
            {overview.streamers_live}
            <span className="text-sm font-normal text-zinc-500">/ {overview.streamers_total}</span>
          </div>
        </div>

        <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-4">
          <div className="text-xs text-zinc-400">Активные задачи ИИ</div>
          <div className="text-2xl font-bold mt-1">
            {
              overview.recent_jobs.filter(
                (j) => j.status === 'running' || j.status === 'queued'
              ).length
            }
          </div>
        </div>

        <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-4">
          <div className="text-xs text-zinc-400">Нарезок в библиотеке</div>
          <div className="text-2xl font-bold mt-1 flex items-baseline gap-2">
            {overview.total_clips}
            <span className="text-xs font-medium text-twitch-400">
              +{overview.new_clips_count} новых
            </span>
          </div>
        </div>

        <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-4">
          <div className="text-xs text-zinc-400">Занято хранилищем</div>
          <div className="text-2xl font-bold mt-1 flex items-baseline gap-2">
            {formatBytes(st.total_used_bytes)}
            <span className="text-xs font-normal text-zinc-500">
              ({st.usage_percent.toFixed(1)}%)
            </span>
          </div>
        </div>
      </div>

      {/* Live Sessions & Buffer Status */}
      <section className="rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-4">
        <h2 className="text-base font-semibold flex items-center gap-2">
          <Radio className="w-4 h-4 text-red-400" />
          Активные Live-буферы и чат-мониторы
        </h2>

        {overview.active_sessions.length === 0 ? (
          <div className="text-sm text-zinc-400 py-4">
            Сейчас нет активных Live-сессий. Когда отслеживаемый стример выйдет в эфир, бот автоматически начнет запись кольцевого буфера.
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
            {overview.active_sessions.map((sess) => (
              <div
                key={sess.id}
                className="rounded-xl bg-surface-850 border border-surface-700/70 p-4 space-y-2.5"
              >
                <div className="flex items-center justify-between">
                  <div className="font-semibold text-white flex items-center gap-2">
                    <span className="w-2 h-2 rounded-full bg-red-500 animate-pulse" />
                    {sess.streamer_login || `Streamer #${sess.streamer_id}`}
                  </div>
                  <span className="text-xs px-2 py-0.5 rounded-full bg-surface-800 border border-surface-700 text-zinc-300">
                    {sess.status}
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2 text-xs text-zinc-300">
                  <div>
                    <div className="text-zinc-500">Буфер</div>
                    <div className="font-mono font-medium">
                      {formatDuration(sess.buffer_duration_sec)} ({sess.buffer_segments_count} сегм.)
                    </div>
                  </div>
                  <div>
                    <div className="text-zinc-500">Вес буфера</div>
                    <div className="font-mono font-medium">{formatBytes(sess.buffer_size_bytes)}</div>
                  </div>
                  <div>
                    <div className="text-zinc-500 flex items-center gap-1">
                      <MessageSquare className="w-3 h-3" /> Чат
                    </div>
                    <div className="font-mono font-medium">
                      {sess.chat_connected ? `${sess.chat_msg_rate.toFixed(1)}/с` : 'переподкл...'}
                    </div>
                  </div>
                </div>

                {sess.error_message && (
                  <div className="text-xs text-amber-300 bg-amber-500/10 border border-amber-500/25 rounded-lg px-2.5 py-1.5">
                    {sess.error_message}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Queue + Storage Breakdown */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <section className="lg:col-span-7 rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-4">
          <h2 className="text-base font-semibold flex items-center gap-2">
            <Cpu className="w-4 h-4 text-twitch-400" />
            Очередь и история задач
          </h2>

          {overview.recent_jobs.length === 0 ? (
            <div className="text-sm text-zinc-400 py-4">Задачи еще не запускались.</div>
          ) : (
            <div className="space-y-2.5 max-h-[420px] overflow-y-auto pr-1">
              {overview.recent_jobs.map((job) => (
                <div
                  key={job.id}
                  className="rounded-xl bg-surface-850 border border-surface-700/70 p-3.5 space-y-2"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-zinc-100 truncate">{job.label}</div>
                      <div className="text-xs text-zinc-500 mt-0.5">
                        Найдено клипов: {job.clips_found} • {new Date(job.created_at).toLocaleString('ru-RU')}
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <JobStatusBadge status={job.status} stage={job.stage} />
                      {(job.status === 'queued' || job.status === 'running') && (
                        <button
                          type="button"
                          onClick={() => void handleCancelJob(job.id)}
                          className="p-1 text-zinc-400 hover:text-red-400"
                          title="Отменить задачу"
                        >
                          <XCircle className="w-4 h-4" />
                        </button>
                      )}
                    </div>
                  </div>

                  {(job.status === 'running' || job.status === 'queued') && (
                    <div className="w-full h-1.5 rounded-full bg-surface-700 overflow-hidden">
                      <div
                        className="h-full bg-twitch-500 transition-all duration-300"
                        style={{ width: `${Math.max(4, job.progress)}%` }}
                      />
                    </div>
                  )}

                  {job.error_message && (
                    <div className="text-xs text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-2.5 py-1.5">
                      {job.error_message}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="lg:col-span-5 rounded-2xl bg-surface-900 border border-surface-700/70 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold flex items-center gap-2">
              <HardDrive className="w-4 h-4 text-emerald-400" />
              Внутреннее хранилище
            </h2>
            <button
              type="button"
              disabled={cleaning}
              onClick={() => void handleCleanup()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-surface-850 hover:bg-surface-800 border border-surface-700 text-xs text-zinc-200"
            >
              <Trash2 className="w-3.5 h-3.5" />
              {cleaning ? 'Очистка...' : 'Очистить старое'}
            </button>
          </div>

          <div className="space-y-2 text-xs">
            <div className="flex justify-between text-zinc-300">
              <span>Использовано: {formatBytes(st.total_used_bytes)}</span>
              <span>Лимит: {formatBytes(st.limit_bytes)}</span>
            </div>
            <div className="w-full h-2.5 rounded-full bg-surface-800 overflow-hidden">
              <div
                className={`h-full rounded-full ${
                  st.is_over_limit ? 'bg-red-500' : 'bg-twitch-500'
                }`}
                style={{ width: `${Math.min(100, st.usage_percent)}%` }}
              />
            </div>
            <div className="text-[11px] text-zinc-500">
              Свободно на диске: {formatBytes(st.disk_free_bytes)} • Путь: {st.storage_root}
            </div>
          </div>

          <div className="space-y-2 pt-2 border-t border-surface-700/60 text-xs">
            {[
              { label: 'Готовые клипы (16:9)', val: st.clips_bytes },
              { label: 'Вертикальные клипы (9:16)', val: st.vertical_bytes },
              { label: 'Кольцевой буфер Live', val: st.ring_buffer_bytes },
              { label: 'Временный кэш VOD', val: st.vod_cache_bytes },
              { label: 'Превью и экспорты', val: st.thumbnails_bytes + st.exports_bytes },
            ].map((row) => (
              <div key={row.label} className="flex items-center justify-between text-zinc-300">
                <span className="text-zinc-400">{row.label}</span>
                <span className="font-mono font-medium">{formatBytes(row.val)}</span>
              </div>
            ))}
          </div>

          {cleanupNotice && (
            <div className="p-2.5 rounded-lg bg-emerald-500/15 border border-emerald-500/35 text-emerald-300 text-xs">
              {cleanupNotice}
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
