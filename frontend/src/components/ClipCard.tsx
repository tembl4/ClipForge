import {
  CheckSquare,
  Download,
  Play,
  Smartphone,
  Square,
  Star,
  Trash2,
} from 'lucide-react'
import type { Clip } from '../types'
import { formatBytes, formatDuration } from '../api/client'
import { CategoryBadge, ScoreBadge, SourceBadge } from './StatusBadge'

interface ClipCardProps {
  clip: Clip
  selected: boolean
  onToggleSelect: (id: string) => void
  onOpenPlayer: (clip: Clip) => void
  onToggleFavorite: (clip: Clip) => void
  onDownload: (clip: Clip) => void
  onDelete: (clip: Clip) => void
}

export function ClipCard({
  clip,
  selected,
  onToggleSelect,
  onOpenPlayer,
  onToggleFavorite,
  onDownload,
  onDelete,
}: ClipCardProps) {
  const isFav = clip.status === 'favorite'

  return (
    <div
      className={`group rounded-2xl bg-surface-900 border transition-all overflow-hidden flex flex-col ${
        selected
          ? 'border-twitch-500 ring-1 ring-twitch-500/40'
          : 'border-surface-700/70 hover:border-surface-600'
      }`}
    >
      {/* Thumbnail + Overlay */}
      <div
        onClick={() => onOpenPlayer(clip)}
        className="relative aspect-video bg-surface-850 cursor-pointer overflow-hidden"
      >
        {clip.thumbnail_url ? (
          <img
            src={`${clip.thumbnail_url}?v=${encodeURIComponent(clip.updated_at)}`}
            alt={clip.title}
            className="w-full h-full object-cover group-hover:scale-[1.03] transition-transform duration-300"
            loading="lazy"
          />
        ) : (
          <div className="w-full h-full flex items-center justify-center text-zinc-600 text-xs">
            Нет превью
          </div>
        )}

        <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/15 to-black/40 opacity-90" />

        {/* Top Row: Checkbox + Source + Score */}
        <div className="absolute top-2.5 left-2.5 right-2.5 flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                onToggleSelect(clip.id)
              }}
              className="p-1 rounded-md bg-black/55 hover:bg-black/80 text-zinc-200 backdrop-blur-sm"
              title="Выбрать для пакетного скачивания"
            >
              {selected ? (
                <CheckSquare className="w-4 h-4 text-twitch-400" />
              ) : (
                <Square className="w-4 h-4 text-zinc-300" />
              )}
            </button>
            <SourceBadge source={clip.source_type} />
            {clip.has_vertical && (
              <span
                className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded bg-emerald-500/85 text-white text-[10px] font-bold"
                title="Готова версия 9:16"
              >
                <Smartphone className="w-3 h-3" />
                9:16
              </span>
            )}
          </div>

          <ScoreBadge score={clip.ai_score} />
        </div>

        {/* Center Play Hover Icon */}
        <div className="absolute inset-0 flex items-center justify-center opacity-0 group-hover:opacity-100 transition-opacity">
          <div className="w-12 h-12 rounded-full bg-twitch-500/90 text-white flex items-center justify-center shadow-xl shadow-black/50">
            <Play className="w-5 h-5 fill-current ml-0.5" />
          </div>
        </div>

        {/* Bottom Row: Streamer + Duration */}
        <div className="absolute bottom-2.5 left-2.5 right-2.5 flex items-center justify-between text-xs">
          <span className="font-semibold text-white drop-shadow truncate max-w-[70%]">
            {clip.streamer_name}
          </span>
          <span className="px-1.5 py-0.5 rounded bg-black/75 text-zinc-100 font-mono text-[11px]">
            {formatDuration(clip.duration_sec)}
          </span>
        </div>
      </div>

      {/* Body */}
      <div className="p-3.5 flex-1 flex flex-col gap-2.5">
        <div className="flex items-center justify-between gap-2">
          <CategoryBadge category={clip.category} />
          <span className="text-[11px] text-zinc-500">
            {formatBytes(clip.file_size_bytes)}
            {clip.downloaded_count > 0 ? ' • Скачан' : ''}
          </span>
        </div>

        <h3
          onClick={() => onOpenPlayer(clip)}
          className="font-semibold text-sm text-zinc-100 line-clamp-2 cursor-pointer hover:text-twitch-400 transition-colors leading-snug"
          title={clip.title}
        >
          {clip.title}
        </h3>

        <p className="text-xs text-zinc-400 line-clamp-2 leading-relaxed flex-1">
          {clip.reason}
        </p>

        {/* Actions */}
        <div className="pt-2 border-t border-surface-700/60 flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() => onToggleFavorite(clip)}
              className={`p-1.5 rounded-lg border transition-colors ${
                isFav
                  ? 'bg-amber-500/15 border-amber-500/40 text-amber-300'
                  : 'bg-surface-850 border-surface-700 text-zinc-400 hover:text-zinc-200'
              }`}
              title={isFav ? 'Убрать из избранного' : 'В избранное'}
            >
              <Star className={`w-4 h-4 ${isFav ? 'fill-current' : ''}`} />
            </button>

            <button
              type="button"
              onClick={() => onDelete(clip)}
              className="p-1.5 rounded-lg bg-surface-850 border border-surface-700 text-zinc-400 hover:text-red-400 hover:border-red-500/40 transition-colors"
              title="Удалить из хранилища"
            >
              <Trash2 className="w-4 h-4" />
            </button>
          </div>

          <button
            type="button"
            onClick={() => onDownload(clip)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-twitch-600 hover:bg-twitch-500 text-white text-xs font-semibold transition-colors"
          >
            <Download className="w-3.5 h-3.5" />
            Скачать
          </button>
        </div>
      </div>
    </div>
  )
}
