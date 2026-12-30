import type {
  AnalysisJob,
  AppSettings,
  Clip,
  ClipCategory,
  ClipListResponse,
  ClipSourceType,
  ClipStatus,
  DashboardOverview,
  LLMProvider,
  StorageStats,
  Streamer,
  VodRecord,
} from '../types'

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  })

  if (!res.ok) {
    let message = `HTTP ${res.status}`
    try {
      const payload = await res.json()
      if (payload?.detail) {
        message = typeof payload.detail === 'string' ? payload.detail : JSON.stringify(payload.detail)
      }
    } catch {
      const txt = await res.text().catch(() => '')
      if (txt) message = txt
    }
    throw new Error(message)
  }

  if (res.status === 204) {
    return undefined as T
  }
  return (await res.json()) as T
}

export const api = {
  // Dashboard
  getDashboardOverview: () => request<DashboardOverview>('/api/dashboard/overview'),
  getJobs: (status?: string) =>
    request<AnalysisJob[]>(`/api/dashboard/jobs${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  cancelJob: (jobId: string) =>
    request<AnalysisJob>(`/api/dashboard/jobs/${jobId}/cancel`, { method: 'POST' }),
  runStorageCleanup: () =>
    request<{ deleted_clips: number; storage: StorageStats }>('/api/dashboard/storage/cleanup', {
      method: 'POST',
    }),

  // Streamers
  getStreamers: () => request<Streamer[]>('/api/streamers'),
  addStreamer: (channel: string, auto_monitor = true) =>
    request<Streamer>('/api/streamers', {
      method: 'POST',
      body: JSON.stringify({ channel, auto_monitor }),
    }),
  updateStreamer: (id: number, payload: { auto_monitor?: boolean; display_name?: string }) =>
    request<Streamer>(`/api/streamers/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  refreshStreamers: () => request<Streamer[]>('/api/streamers/refresh', { method: 'POST' }),
  deleteStreamer: (id: number) => request<void>(`/api/streamers/${id}`, { method: 'DELETE' }),

  // VODs
  getStreamerVods: (streamerId: number) => request<VodRecord[]>(`/api/vods/channel/${streamerId}`),
  resolveVodUrl: (vodUrl: string) =>
    request<VodRecord>(`/api/vods/resolve?vod_url=${encodeURIComponent(vodUrl)}`, {
      method: 'POST',
    }),
  startVodAnalysis: (payload: {
    vod_url: string
    range_start_sec?: number | null
    range_end_sec?: number | null
    min_score_override?: number | null
    streamer_login?: string | null
  }) =>
    request<AnalysisJob>('/api/vods/analyze', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Clips («Нарезки»)
  getClips: (params: {
    streamer_login?: string
    category?: ClipCategory | ''
    status?: ClipStatus | ''
    source_type?: ClipSourceType | ''
    min_score?: number
    search?: string
    sort_by?: string
    limit?: number
    offset?: number
  }) => {
    const qs = new URLSearchParams()
    if (params.streamer_login) qs.set('streamer_login', params.streamer_login)
    if (params.category) qs.set('category', params.category)
    if (params.status) qs.set('status', params.status)
    if (params.source_type) qs.set('source_type', params.source_type)
    if (params.min_score && params.min_score > 0) qs.set('min_score', String(params.min_score))
    if (params.search?.trim()) qs.set('search', params.search.trim())
    if (params.sort_by) qs.set('sort_by', params.sort_by)
    if (params.limit) qs.set('limit', String(params.limit))
    if (params.offset) qs.set('offset', String(params.offset))
    return request<ClipListResponse>(`/api/clips?${qs.toString()}`)
  },
  getClipFacets: () =>
    request<{ streamers: { login: string; name: string; count: number }[] }>('/api/clips/facets'),
  getClip: (clipId: string) => request<Clip>(`/api/clips/${clipId}`),
  updateClip: (
    clipId: string,
    payload: { title?: string; status?: ClipStatus; category?: ClipCategory }
  ) =>
    request<Clip>(`/api/clips/${clipId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  trimClip: (clipId: string, start_sec: number, end_sec: number) =>
    request<AnalysisJob>(`/api/clips/${clipId}/trim`, {
      method: 'POST',
      body: JSON.stringify({ start_sec, end_sec }),
    }),
  renderVerticalClip: (
    clipId: string,
    burn_subtitles: boolean,
    crop_mode: 'center_blur' | 'center_crop'
  ) =>
    request<AnalysisJob>(`/api/clips/${clipId}/vertical`, {
      method: 'POST',
      body: JSON.stringify({ burn_subtitles, crop_mode }),
    }),
  deleteClip: (clipId: string) => request<void>(`/api/clips/${clipId}`, { method: 'DELETE' }),

  triggerSingleDownload: (clipId: string, variant: 'horizontal' | 'vertical' = 'horizontal') => {
    const pv = (window as unknown as {
      pywebview?: {
        api?: {
          save_clip_as?: (id: string, variant: string, name: string) => Promise<unknown>
        }
      }
    }).pywebview?.api
    if (pv?.save_clip_as) {
      const suffix = variant === 'vertical' ? '_9x16' : ''
      void pv.save_clip_as(clipId, variant, `clip_${clipId.slice(0, 8)}${suffix}.mp4`)
      return
    }
    const a = document.createElement('a')
    a.href = `/api/clips/${clipId}/download?variant=${variant}`
    a.rel = 'noopener'
    document.body.appendChild(a)
    a.click()
    a.remove()
  },

  downloadBatchZip: async (
    clipIds: string[],
    variant: 'horizontal' | 'vertical' = 'horizontal'
  ): Promise<void> => {
    const pv = (window as unknown as {
      pywebview?: {
        api?: {
          save_batch_zip_as?: (ids: string[], variant: string) => Promise<unknown>
        }
      }
    }).pywebview?.api
    if (pv?.save_batch_zip_as) {
      await pv.save_batch_zip_as(clipIds, variant)
      return
    }
    const res = await fetch('/api/clips/download-batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip_ids: clipIds, variant }),
    })
    if (!res.ok) {
      throw new Error('Не удалось сформировать ZIP-архив.')
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = blobUrl
    a.download = 'twitch_clips_bundle.zip'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },

  mergeClipsToFullVideo: async (
    clipIds: string[],
    mode: 'download' | 'save',
    title?: string
  ): Promise<Clip | void> => {
    if (mode === 'download') {
      const pv = (window as unknown as {
        pywebview?: {
          api?: {
            save_merged_video_as?: (ids: string[]) => Promise<unknown>
          }
        }
      }).pywebview?.api
      if (pv?.save_merged_video_as) {
        await pv.save_merged_video_as(clipIds)
        return
      }
    }
    const res = await fetch('/api/clips/merge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clip_ids: clipIds, mode, title }),
    })
    if (!res.ok) {
      let msg = 'Не удалось склеить видео.'
      try {
        const err = await res.json()
        if (err?.detail) msg = String(err.detail)
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    if (mode === 'save') {
      return (await res.json()) as Clip
    }
    const blob = await res.blob()
    const blobUrl = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = blobUrl
    a.download = 'clipforge_full_video.mp4'
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(blobUrl), 5000)
  },

  // Settings
  getSettings: () => request<AppSettings>('/api/settings'),
  updateSettings: (payload: Record<string, unknown>) =>
    request<AppSettings>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),
  testTwitch: (twitch_client_id?: string, twitch_client_secret?: string) =>
    request<{ status: string; message: string }>('/api/settings/test-twitch', {
      method: 'POST',
      body: JSON.stringify({ twitch_client_id, twitch_client_secret }),
    }),
  testLLM: (payload: {
    llm_provider?: LLMProvider
    llm_api_key?: string
    llm_model?: string
    llm_base_url?: string
  }) =>
    request<{ status: string; message: string }>('/api/settings/test-llm', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
}

export function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 Б'
  const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ']
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)))
  const val = bytes / Math.pow(1024, idx)
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`
}

export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  if (h > 0) {
    return `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
  }
  return `${m}:${String(sec).padStart(2, '0')}`
}

export function formatPreciseTime(seconds: number): string {
  const s = Math.max(0, seconds)
  const m = Math.floor(s / 60)
  const rem = (s % 60).toFixed(1)
  return `${m}:${rem.padStart(4, '0')}`
}

export function parseTimecodeToSeconds(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const parts = trimmed.split(':').map((p) => Number(p))
  if (parts.some((n) => Number.isNaN(n) || n < 0)) return null
  if (parts.length === 1) return parts[0]
  if (parts.length === 2) return parts[0] * 60 + parts[1]
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2]
  return null
}

export function secondsToHms(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`
}
