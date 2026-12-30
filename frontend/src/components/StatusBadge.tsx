import type { ClipCategory, ClipSourceType, JobStatus } from '../types'

const CATEGORY_STYLES: Record<ClipCategory, { label: string; cls: string }> = {
  debate: {
    label: 'Спор / Дебаты',
    cls: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  },
  situation: {
    label: 'Интересная ситуация',
    cls: 'bg-sky-500/15 text-sky-300 border-sky-500/30',
  },
  humor: {
    label: 'Юмор / Рофл',
    cls: 'bg-pink-500/15 text-pink-300 border-pink-500/30',
  },
  highlight: {
    label: 'Хайлайт / Эмоции',
    cls: 'bg-twitch-500/20 text-twitch-400 border-twitch-500/35',
  },
}

const JOB_STAGE_LABELS: Record<string, string> = {
  queued: 'В очереди',
  resolving_metadata: 'Чтение метаданных',
  downloading_audio: 'Скачивание аудио',
  downloading_chat: 'Загрузка чата',
  transcribing: 'Распознавание речи (Whisper)',
  analyzing_audio: 'Анализ динамики звука',
  scoring_llm: 'ИИ-оценка моментов (LLM)',
  cutting_clips: 'Нарезка найденных клипов',
  rendering: 'Перерендер подрезки',
  rendering_vertical: 'Рендер 9:16 + субтитры',
  done: 'Завершено',
  failed: 'Ошибка',
  cancelled: 'Отменено',
}

export function CategoryBadge({ category }: { category: ClipCategory }) {
  const info = CATEGORY_STYLES[category] ?? CATEGORY_STYLES.highlight
  return (
    <span className={`inline-flex items-center px-2 py-0.5 text-xs font-medium rounded-md border ${info.cls}`}>
      {info.label}
    </span>
  )
}

export function SourceBadge({ source }: { source: ClipSourceType }) {
  if (source === 'LIVE') {
    return (
      <span className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-bold tracking-wide rounded bg-red-500/90 text-white shadow">
        <span className="w-1.5 h-1.5 rounded-full bg-white animate-pulse" />
        LIVE
      </span>
    )
  }
  return (
    <span className="inline-flex items-center px-2 py-0.5 text-[11px] font-bold tracking-wide rounded bg-indigo-500/90 text-white shadow">
      VOD
    </span>
  )
}

export function ScoreBadge({ score }: { score: number }) {
  let cls = 'bg-zinc-800 text-zinc-200 border-zinc-700'
  if (score >= 85) {
    cls = 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
  } else if (score >= 70) {
    cls = 'bg-twitch-500/25 text-twitch-400 border-twitch-500/40'
  } else if (score >= 55) {
    cls = 'bg-amber-500/20 text-amber-300 border-amber-500/35'
  }
  return (
    <span className={`inline-flex items-center px-2 py-0.5 text-xs font-bold rounded-md border ${cls}`}>
      ИИ {score}/100
    </span>
  )
}

export function JobStatusBadge({ status, stage }: { status: JobStatus; stage: string }) {
  const stageText = JOB_STAGE_LABELS[stage] || stage
  const styles: Record<JobStatus, string> = {
    queued: 'bg-zinc-800 text-zinc-300 border-zinc-700',
    running: 'bg-twitch-500/20 text-twitch-400 border-twitch-500/40',
    completed: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35',
    failed: 'bg-red-500/15 text-red-300 border-red-500/35',
    cancelled: 'bg-zinc-800/80 text-zinc-400 border-zinc-700',
  }
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 text-xs font-medium rounded-full border ${styles[status]}`}>
      {status === 'running' && <span className="w-1.5 h-1.5 rounded-full bg-twitch-400 animate-ping" />}
      {stageText}
    </span>
  )
}
