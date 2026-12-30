import { useCallback, useEffect, useState } from 'react'
import {
  CheckSquare,
  Download,
  Filter,
  Loader2,
  RefreshCw,
  Scissors,
  Search,
  Star,
  XSquare,
} from 'lucide-react'
import type { Clip, ClipCategory, ClipSourceType, ClipStatus } from '../types'
import { api } from '../api/client'
import { ClipCard } from '../components/ClipCard'
import { ClipPlayerModal } from '../components/ClipPlayerModal'
import { getThemePreferences } from '../utils/theme'

interface ClipsLibraryPageProps {
  onMutateClips?: () => void
}

export function ClipsLibraryPage({ onMutateClips }: ClipsLibraryPageProps) {
  const [clips, setClips] = useState<Clip[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [streamersFacet, setStreamersFacet] = useState<{ login: string; name: string; count: number }[]>([])

  // Фильтры
  const [search, setSearch] = useState('')
  const [streamerLogin, setStreamerLogin] = useState('')
  const [category, setCategory] = useState<ClipCategory | ''>('')
  const [sourceType, setSourceType] = useState<ClipSourceType | ''>('')
  const [status, setStatus] = useState<ClipStatus | ''>('')
  const [minScore, setMinScore] = useState(0)
  const [sortBy, setSortBy] = useState('newest')

  // Пакетный выбор
  const [selectMode, setSelectMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [exportFormat, setExportFormat] = useState<'zip_16_9' | 'zip_9_16' | 'mp4_single' | 'mp4_save'>('zip_16_9')
  const [exportLoading, setExportLoading] = useState(false)
  const [activeClip, setActiveClip] = useState<Clip | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const compactGrid = getThemePreferences().compactGrid

  const loadClips = useCallback(async () => {
    setLoading(true)
    setErrorMsg(null)
    try {
      const [res, facets] = await Promise.all([
        api.getClips({
          search,
          streamer_login: streamerLogin || undefined,
          category,
          source_type: sourceType,
          status,
          min_score: minScore,
          sort_by: sortBy,
          limit: 48,
        }),
        api.getClipFacets(),
      ])
      setClips(res.items)
      setTotal(res.total)
      setStreamersFacet(facets.streamers)
    } catch (e) {
      setErrorMsg((e as Error).message)
    } finally {
      setLoading(false)
    }
  }, [search, streamerLogin, category, sourceType, status, minScore, sortBy])

  useEffect(() => {
    const t = setTimeout(() => {
      void loadClips()
    }, 150)
    return () => clearTimeout(t)
  }, [loadClips])

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const selectAllVisible = () => {
    setSelectedIds(new Set(clips.map((c) => c.id)))
  }

  const clearSelection = () => {
    setSelectedIds(new Set())
  }

  const handleToggleFavorite = async (clip: Clip) => {
    const nextStatus: ClipStatus = clip.status === 'favorite' ? 'new' : 'favorite'
    try {
      const updated = await api.updateClip(clip.id, { status: nextStatus })
      setClips((prev) => prev.map((c) => (c.id === updated.id ? updated : c)))
      onMutateClips?.()
    } catch (e) {
      setErrorMsg((e as Error).message)
    }
  }

  const handleDeleteClip = async (clip: Clip) => {
    if (!window.confirm(`Удалить «${clip.title}» из хранилища?`)) return
    try {
      await api.deleteClip(clip.id)
      setClips((prev) => prev.filter((c) => c.id !== clip.id))
      setSelectedIds((prev) => {
        const next = new Set(prev)
        next.delete(clip.id)
        return next
      })
      onMutateClips?.()
    } catch (e) {
      setErrorMsg((e as Error).message)
    }
  }

  const handleBatchFavorite = async () => {
    for (const id of selectedIds) {
      await api.updateClip(id, { status: 'favorite' })
    }
    clearSelection()
    void loadClips()
    onMutateClips?.()
  }

  const handleExportSelected = async () => {
    if (selectedIds.size === 0) return
    setExportLoading(true)
    setErrorMsg(null)
    try {
      const ids = Array.from(selectedIds)
      if (exportFormat === 'zip_16_9') {
        await api.downloadBatchZip(ids, 'horizontal')
      } else if (exportFormat === 'zip_9_16') {
        await api.downloadBatchZip(ids, 'vertical')
      } else if (exportFormat === 'mp4_single') {
        await api.mergeClipsToFullVideo(ids, 'download')
      } else if (exportFormat === 'mp4_save') {
        await api.mergeClipsToFullVideo(ids, 'save')
        clearSelection()
      }
      void loadClips()
      onMutateClips?.()
    } catch (e) {
      setErrorMsg((e as Error).message)
    } finally {
      setExportLoading(false)
    }
  }

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold tracking-tight flex items-center gap-2.5">
            <Scissors className="w-6 h-6 text-twitch-400" />
            Нарезки
            <span className="text-sm font-medium px-2.5 py-0.5 rounded-full bg-surface-800 border border-surface-700 text-zinc-300">
              {total}
            </span>
          </h1>
          <p className="text-sm text-zinc-400 mt-0.5">
            Внутренняя медиабиблиотека. Просматривайте, подрезайте и скачивайте на ПК только лучшие клипы.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadClips()}
          className="self-start inline-flex items-center gap-2 px-3.5 py-2 rounded-xl bg-surface-850 hover:bg-surface-800 border border-surface-700 text-sm text-zinc-200"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          Обновить
        </button>
      </div>

      {/* Status Tabs + Filter Toolbar */}
      <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-xl bg-surface-950 p-1 border border-surface-700/70">
            {(
              [
                { id: '', label: 'Все' },
                { id: 'new', label: 'Новые' },
                { id: 'favorite', label: 'Избранное' },
                { id: 'archived', label: 'Архив' },
              ] as const
            ).map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => setStatus(tab.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                  status === tab.id
                    ? 'bg-twitch-500 text-white'
                    : 'text-zinc-400 hover:text-zinc-100'
                }`}
              >
                {tab.label}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setSelectMode((v) => !v)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-medium ${
                selectMode
                  ? 'bg-twitch-500/20 border-twitch-500 text-zinc-100'
                  : 'bg-surface-850 hover:bg-surface-800 border-surface-700 text-zinc-300'
              }`}
            >
              <CheckSquare className="w-3.5 h-3.5" />
              {selectMode ? 'Режим выбора: ВКЛ' : 'Выбрать клипы'}
            </button>
            <button
              type="button"
              onClick={selectedIds.size === clips.length && clips.length > 0 ? clearSelection : selectAllVisible}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-surface-850 hover:bg-surface-800 border border-surface-700 text-xs text-zinc-300"
            >
              {selectedIds.size > 0 ? <XSquare className="w-3.5 h-3.5" /> : <CheckSquare className="w-3.5 h-3.5" />}
              {selectedIds.size > 0 ? `Снять (${selectedIds.size})` : 'Выбрать все'}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-2.5">
          {/* Search */}
          <div className="relative lg:col-span-2">
            <Search className="w-4 h-4 text-zinc-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Поиск по заголовку, причине, речи..."
              className="w-full pl-9 pr-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-zinc-100 placeholder:text-zinc-500 focus:outline-none focus:border-twitch-500"
            />
          </div>

          {/* Streamer Filter */}
          <select
            value={streamerLogin}
            onChange={(e) => setStreamerLogin(e.target.value)}
            className="px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-zinc-200 focus:outline-none focus:border-twitch-500"
          >
            <option value="">Все стримеры</option>
            {streamersFacet.map((s) => (
              <option key={s.login} value={s.login}>
                {s.name} ({s.count})
              </option>
            ))}
          </select>

          {/* Category Filter */}
          <select
            value={category}
            onChange={(e) => setCategory(e.target.value as ClipCategory | '')}
            className="px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-zinc-200 focus:outline-none focus:border-twitch-500"
          >
            <option value="">Все типы моментов</option>
            <option value="debate">Спор / Дебаты</option>
            <option value="situation">Интересная ситуация</option>
            <option value="humor">Юмор / Рофл</option>
            <option value="highlight">Хайлайт / Эмоции</option>
          </select>

          {/* Source Filter */}
          <select
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as ClipSourceType | '')}
            className="px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-zinc-200 focus:outline-none focus:border-twitch-500"
          >
            <option value="">LIVE + VOD</option>
            <option value="LIVE">Только LIVE</option>
            <option value="VOD">Только VOD</option>
          </select>

          {/* Sort */}
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            className="px-3 py-2 rounded-xl bg-surface-850 border border-surface-700 text-sm text-zinc-200 focus:outline-none focus:border-twitch-500"
          >
            <option value="newest">Новые → Прошлые</option>
            <option value="score_desc">Макс. рейтинг ИИ</option>
            <option value="duration_desc">По длительности</option>
            <option value="oldest">Прошлые → Новые</option>
          </select>
        </div>

        {/* Min Score Slider */}
        <div className="flex items-center gap-3 pt-1 text-xs text-zinc-400">
          <span className="inline-flex items-center gap-1.5 shrink-0">
            <Filter className="w-3.5 h-3.5 text-twitch-400" />
            Мин. рейтинг ИИ: <strong className="text-zinc-100">{minScore}</strong>
          </span>
          <input
            type="range"
            min={0}
            max={95}
            step={5}
            value={minScore}
            onChange={(e) => setMinScore(Number(e.target.value))}
            className="w-48 accent-twitch-500"
          />
        </div>
      </div>

      {/* Batch Action Bar */}
      {selectedIds.size > 0 && (
        <div className="sticky top-3 z-20 rounded-xl bg-twitch-600/20 border border-twitch-500/50 backdrop-blur-md px-4 py-3 flex flex-wrap items-center justify-between gap-3 shadow-lg">
          <span className="text-sm font-semibold text-white">
            Выбрано клипов: {selectedIds.size}
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleBatchFavorite}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 border border-amber-500/40 text-amber-200 text-xs font-semibold"
            >
              <Star className="w-3.5 h-3.5" />
              В избранное
            </button>
            <select
              value={exportFormat}
              onChange={(e) =>
                setExportFormat(
                  e.target.value as 'zip_16_9' | 'zip_9_16' | 'mp4_single' | 'mp4_save'
                )
              }
              className="px-3 py-1.5 rounded-full bg-surface-900 border border-surface-700 text-xs text-zinc-100 focus:outline-none focus:border-twitch-500"
            >
              <option value="zip_16_9">Формат: Архив ZIP (16:9)</option>
              <option value="zip_9_16">Формат: Архив ZIP (9:16)</option>
              <option value="mp4_single">Формат: Одно видео MP4 (16:9)</option>
              <option value="mp4_save">Формат: Склеить и сохранить в Нарезки</option>
            </select>

            <button
              type="button"
              disabled={exportLoading}
              onClick={() => void handleExportSelected()}
              className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-lg bg-twitch-600 hover:bg-twitch-500 disabled:opacity-50 text-white text-xs font-semibold"
            >
              {exportLoading ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Download className="w-3.5 h-3.5" />
              )}
              {exportFormat === 'mp4_save' ? 'Сохранить выбранные' : 'Скачать выбранные'}
            </button>
          </div>
        </div>
      )}

      {errorMsg && (
        <div className="p-3 rounded-xl bg-red-500/15 border border-red-500/35 text-red-300 text-sm">
          {errorMsg}
        </div>
      )}

      {/* Clips Grid */}
      {loading && clips.length === 0 ? (
        <div className="py-20 flex items-center justify-center text-zinc-400 gap-2">
          <Loader2 className="w-5 h-5 animate-spin text-twitch-400" />
          Загрузка нарезок...
        </div>
      ) : clips.length === 0 ? (
        <div className="rounded-2xl bg-surface-900 border border-surface-700/70 p-12 text-center space-y-2">
          <Scissors className="w-10 h-10 text-zinc-600 mx-auto" />
          <div className="text-base font-semibold text-zinc-200">Нарезки пока не найдены</div>
          <p className="text-sm text-zinc-400 max-w-md mx-auto">
            Добавьте стримера для Live-мониторинга или запустите разбор прошедшего стрима во вкладке «Анализ VOD».
          </p>
        </div>
      ) : (
        <div
          className={`grid grid-cols-1 sm:grid-cols-2 ${
            compactGrid ? 'xl:grid-cols-4' : 'xl:grid-cols-3'
          } gap-4`}
        >
          {clips.map((clip) => (
            <ClipCard
              key={clip.id}
              clip={clip}
              selected={selectedIds.has(clip.id)}
              onToggleSelect={toggleSelect}
              onOpenPlayer={(c) => {
                if (selectMode) {
                  toggleSelect(c.id)
                } else {
                  setActiveClip(c)
                }
              }}
              onToggleFavorite={handleToggleFavorite}
              onDownload={(c) => {
                api.triggerSingleDownload(c.id, 'horizontal')
                setTimeout(() => void loadClips(), 800)
              }}
              onDelete={handleDeleteClip}
            />
          ))}
        </div>
      )}

      {activeClip && (
        <ClipPlayerModal
          clip={activeClip}
          onClose={() => setActiveClip(null)}
          onClipUpdated={(updated) => {
            setClips((prev) => prev.map((c) => (c.id === updated.id ? updated : c)))
            setActiveClip(updated)
            onMutateClips?.()
          }}
          onClipDeleted={(deletedId) => {
            setClips((prev) => prev.filter((c) => c.id !== deletedId))
            onMutateClips?.()
          }}
        />
      )}
    </div>
  )
}
