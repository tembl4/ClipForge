import React, { useEffect, useState } from 'react'
import {
  ExternalLink,
  Film,
  Loader2,
  Play,
  Plus,
  Radio,
  RefreshCw,
  Trash2,
  Users,
  X,
} from 'lucide-react'
import type { Streamer } from '../types'
import { api } from '../api/client'

interface StreamersPageProps {
  onOpenStreamerVods: (streamerId: number) => void
  onChanged?: () => void
}

export function StreamersPage({ onOpenStreamerVods, onChanged }: StreamersPageProps) {
  const [streamers, setStreamers] = useState<Streamer[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [channelInput, setChannelInput] = useState('')
  const [autoMonitor, setAutoMonitor] = useState(true)
  const [adding, setAdding] = useState(false)
  const [watchingStreamer, setWatchingStreamer] = useState<Streamer | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const load = async () => {
    setLoading(true)
    try {
      setStreamers(await api.getStreamers())
    } catch (e) {
      setErrorMsg((e as Error).message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!channelInput.trim()) return
    setAdding(true)
    setErrorMsg(null)
    try {
      const created = await api.addStreamer(channelInput.trim(), autoMonitor)
      setStreamers((prev) => [created, ...prev])
      setChannelInput('')
      onChanged?.()
    } catch (err) {
      setErrorMsg((err as Error).message)
    } finally {
      setAdding(false)
    }
  }

  const handleRefreshAll = async () => {
    setRefreshing(true)
    setErrorMsg(null)
    try {
      const updated = await api.refreshStreamers()
      setStreamers(updated)
      onChanged?.()
    } catch (err) {
      setErrorMsg((err as Error).message)
    } finally {
      setRefreshing(false)
    }
  }

  const handleToggleAutoMonitor = async (s: Streamer) => {
    try {
      const updated = await api.updateStreamer(s.id, { auto_monitor: !s.auto_monitor })
      setStreamers((prev) => prev.map((item) => (item.id === s.id ? updated : item)))
      onChanged?.()
    } catch (err) {
      setErrorMsg((err as Error).message)
    }
  }

  const handleDelete = async (s: Streamer) => {
    if (!window.confirm(`Удалить стримера ${s.display_name} из отслеживания? (Созданные клипы останутся во вкладке «Нарезки».)`)) {
      return
    }
    try {
      await api.deleteStreamer(s.id)
      setStreamers((prev) => prev.filter((item) => item.id !== s.id))
      onChanged?.()
    } catch (err) {
      setErrorMsg((err as Error).message)
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2.5">
            <Users className="w-6 h-6 text-twitch-400" />
            Стримеры
          </h1>
          <p className="text-sm text-zinc-400 mt-0.5">
            Добавляйте каналы по нику или ссылке. При старте эфира бот автоматически включает кольцевой буфер и чат-анализатор.
          </p>
        </div>

        <button
          type="button"
          disabled={refreshing}
          onClick={() => void handleRefreshAll()}
          className="self-start inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-surface-850 hover:bg-surface-800 border border-surface-700 text-sm text-zinc-200"
        >
          <RefreshCw className={`w-4 h-4 ${refreshing ? 'animate-spin' : ''}`} />
          Проверить статусы
        </button>
      </div>

      {/* Add Form */}
      <form
        onSubmit={handleAdd}
        className="rounded-2xl bg-surface-900 border border-surface-700/70 p-4 flex flex-col sm:flex-row items-stretch sm:items-center gap-3"
      >
        <input
          type="text"
          value={channelInput}
          onChange={(e) => setChannelInput(e.target.value)}
          placeholder="Ник или ссылка (например: bratishkinoff или https://www.twitch.tv/evelone192)"
          className="flex-1 px-4 py-2.5 rounded-xl bg-surface-850 border border-surface-700 text-sm text-white placeholder:text-zinc-500 focus:outline-none focus:border-twitch-500"
        />

        <label className="inline-flex items-center gap-2 text-sm text-zinc-300 px-2 cursor-pointer shrink-0">
          <input
            type="checkbox"
            checked={autoMonitor}
            onChange={(e) => setAutoMonitor(e.target.checked)}
            className="rounded accent-twitch-500"
          />
          Авто-мониторинг Live
        </label>

        <button
          type="submit"
          disabled={adding || !channelInput.trim()}
          className="inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl bg-twitch-600 hover:bg-twitch-500 disabled:opacity-50 text-white text-sm font-semibold shrink-0"
        >
          {adding ? <Loader2 className="w-4 h-4 animate-spin" /> : <Plus className="w-4 h-4" />}
          Добавить канал
        </button>
      </form>

      {errorMsg && (
        <div className="p-3 rounded-xl bg-red-500/15 border border-red-500/35 text-red-300 text-sm">
          {errorMsg}
        </div>
      )}

      {/* Streamers Grid */}
      {loading ? (
        <div className="py-16 text-center text-zinc-400">Загрузка списка каналов...</div>
      ) : streamers.length === 0 ? (
        <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-10 text-center space-y-2">
          <Users className="w-9 h-9 text-zinc-600 mx-auto" />
          <div className="font-semibold text-zinc-200">Нет отслеживаемых стримеров</div>
          <p className="text-sm text-zinc-400">Введите ник или ссылку на Twitch выше, чтобы начать.</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          {streamers.map((s) => (
            <div
              key={s.id}
              className={`rounded-2xl bg-surface-900 border p-4 flex flex-col gap-3 transition-colors ${
                s.is_live ? 'border-red-500/45' : 'border-surface-700/70'
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3 min-w-0">
                  {s.profile_image_url ? (
                    <img
                      src={s.profile_image_url}
                      alt={s.display_name}
                      className="w-11 h-11 rounded-full object-cover border border-surface-600 shrink-0"
                    />
                  ) : (
                    <div className="w-11 h-11 rounded-full bg-twitch-500/20 border border-twitch-500/40 flex items-center justify-center font-bold text-twitch-300 shrink-0">
                      {s.display_name.slice(0, 2).toUpperCase()}
                    </div>
                  )}

                  <div className="min-w-0">
                    <div className="font-semibold text-white flex items-center gap-1.5 truncate">
                      {s.display_name}
                      <a
                        href={s.channel_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-zinc-500 hover:text-twitch-400"
                      >
                        <ExternalLink className="w-3.5 h-3.5" />
                      </a>
                    </div>
                    <div className="text-xs text-zinc-500">@{s.login}</div>
                  </div>
                </div>

                {s.is_live ? (
                  <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-red-500/20 border border-red-500/40 text-red-300 text-xs font-semibold shrink-0">
                    <Radio className="w-3.5 h-3.5 animate-pulse" />
                    LIVE • {s.viewer_count.toLocaleString('ru-RU')}
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full bg-surface-850 border border-surface-700 text-zinc-400 text-xs shrink-0">
                    Offline
                  </span>
                )}
              </div>

              {s.is_live && (s.current_title || s.current_game) && (
                <div className="rounded-xl bg-surface-850 border border-surface-700/60 p-2.5 text-xs space-y-1">
                  {s.current_game && (
                    <div className="text-twitch-400 font-semibold">{s.current_game}</div>
                  )}
                  {s.current_title && (
                    <div className="text-zinc-300 line-clamp-2">{s.current_title}</div>
                  )}
                </div>
              )}

              <div className="mt-auto pt-3 border-t border-surface-700/60 flex items-center justify-between gap-2">
                <label className="inline-flex items-center gap-2 text-xs text-zinc-300 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={s.auto_monitor}
                    onChange={() => void handleToggleAutoMonitor(s)}
                    className="rounded accent-twitch-500"
                  />
                  Авто-мониторинг
                </label>

                <div className="flex items-center gap-1.5">
                  {s.is_live && (
                    <button
                      type="button"
                      onClick={() => setWatchingStreamer(s)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-twitch-600 hover:bg-twitch-500 text-xs font-semibold text-white"
                    >
                      <Play className="w-3.5 h-3.5 fill-current" />
                      Смотреть
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onOpenStreamerVods(s.id)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface-850 hover:bg-surface-800 border border-surface-700 text-xs text-zinc-200"
                  >
                    <Film className="w-3.5 h-3.5 text-twitch-400" />
                    VODs
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDelete(s)}
                    className="p-1.5 rounded-lg bg-surface-850 hover:bg-red-500/15 border border-surface-700 hover:border-red-500/40 text-zinc-400 hover:text-red-300"
                    title="Удалить стримера"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {watchingStreamer && (
        <div
          className="fixed inset-0 z-50 bg-black/85 backdrop-blur-sm flex items-center justify-center p-3 sm:p-6"
          onClick={() => setWatchingStreamer(null)}
        >
          <div
            className="w-full max-w-6xl rounded-2xl bg-surface-900 border border-surface-700 shadow-2xl overflow-hidden flex flex-col"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-3 border-b border-surface-700/70 flex items-center justify-between bg-surface-850">
              <div className="flex items-center gap-2.5">
                <span className="w-2.5 h-2.5 rounded-full bg-red-500 animate-pulse" />
                <span className="font-semibold text-white">{watchingStreamer.display_name}</span>
                <span className="text-xs text-zinc-400">Прямой эфир внутри ClipForge</span>
              </div>
              <button
                type="button"
                onClick={() => setWatchingStreamer(null)}
                className="p-1.5 rounded-lg text-zinc-400 hover:text-white hover:bg-surface-700"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-12 h-[72vh]">
              <div className="lg:col-span-9 bg-black">
                <iframe
                  src={`https://player.twitch.tv/?channel=${encodeURIComponent(
                    watchingStreamer.login
                  )}&parent=${encodeURIComponent(window.location.hostname || '127.0.0.1')}&muted=false`}
                  className="w-full h-full border-0"
                  allowFullScreen
                />
              </div>
              <div className="lg:col-span-3 border-t lg:border-t-0 lg:border-l border-surface-700 bg-surface-950">
                <iframe
                  src={`https://www.twitch.tv/embed/${encodeURIComponent(
                    watchingStreamer.login
                  )}/chat?parent=${encodeURIComponent(window.location.hostname || '127.0.0.1')}&darkpopout`}
                  className="w-full h-full border-0"
                />
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
