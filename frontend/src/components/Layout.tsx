import React from 'react'
import {
  Activity,
  Film,
  HardDrive,
  Radio,
  Scissors,
  Settings,
  Users,
} from 'lucide-react'
import type { DashboardOverview, NavTab } from '../types'
import { formatBytes } from '../api/client'

interface LayoutProps {
  activeTab: NavTab
  onTabChange: (tab: NavTab) => void
  overview: DashboardOverview | null
  children: React.ReactNode
}

const NAV_ITEMS: { id: NavTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: 'clips', label: 'Нарезки', icon: Scissors },
  { id: 'dashboard', label: 'Мониторинг', icon: Activity },
  { id: 'streamers', label: 'Стримеры', icon: Users },
  { id: 'vods', label: 'Анализ VOD', icon: Film },
  { id: 'settings', label: 'Настройки', icon: Settings },
]

export function Layout({ activeTab, onTabChange, overview, children }: LayoutProps) {
  const activeJobsCount =
    overview?.recent_jobs.filter((j) => j.status === 'running' || j.status === 'queued').length ?? 0
  const usagePct = overview?.storage.usage_percent ?? 0

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-surface-950 text-zinc-100">
      {/* Sidebar */}
      <aside className="w-full lg:w-64 shrink-0 bg-surface-900 border-b lg:border-b-0 lg:border-r border-surface-700/70 flex flex-col">
        <div className="px-5 py-4 flex items-center justify-between lg:justify-start gap-3 border-b border-surface-700/60">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-twitch-500 to-indigo-600 flex items-center justify-center shadow-lg shadow-twitch-500/25">
              <Scissors className="w-5 h-5 text-white" />
            </div>
            <div>
              <div className="font-bold tracking-tight text-base leading-tight">ClipForge</div>
              <div className="text-[11px] text-zinc-400">Twitch AI Clipper</div>
            </div>
          </div>

          {overview && overview.streamers_live > 0 && (
            <span className="lg:hidden inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-red-500/20 text-red-300 text-xs font-semibold">
              <Radio className="w-3.5 h-3.5 animate-pulse" />
              {overview.streamers_live} LIVE
            </span>
          )}
        </div>

        <nav className="flex lg:flex-col gap-1 p-2.5 overflow-x-auto">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = activeTab === item.id
            return (
              <button
                key={item.id}
                onClick={() => onTabChange(item.id)}
                className={`flex items-center justify-between gap-2.5 px-3.5 py-2.5 rounded-xl text-sm font-medium transition-all shrink-0 ${
                  active
                    ? 'bg-twitch-500/15 text-white border border-twitch-500/40 shadow-sm'
                    : 'text-zinc-400 hover:text-zinc-100 hover:bg-surface-800 border border-transparent'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className={`w-4 h-4 ${active ? 'text-twitch-400' : 'text-zinc-400'}`} />
                  {item.label}
                </span>

                {item.id === 'clips' && overview && overview.new_clips_count > 0 && (
                  <span className="px-1.5 py-0.5 text-[11px] font-bold rounded-full bg-twitch-500 text-white">
                    {overview.new_clips_count}
                  </span>
                )}
                {item.id === 'dashboard' && activeJobsCount > 0 && (
                  <span className="px-1.5 py-0.5 text-[11px] font-bold rounded-full bg-amber-500/25 text-amber-300">
                    {activeJobsCount}
                  </span>
                )}
                {item.id === 'streamers' && overview && overview.streamers_live > 0 && (
                  <span className="px-1.5 py-0.5 text-[11px] font-bold rounded-full bg-red-500/25 text-red-300">
                    {overview.streamers_live}
                  </span>
                )}
              </button>
            )
          })}
        </nav>

        {/* Bottom Storage & Live Status Widget */}
        <div className="hidden lg:block mt-auto p-4 border-t border-surface-700/60 space-y-3">
          <div className="rounded-xl bg-surface-850 border border-surface-700/60 p-3 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="flex items-center gap-1.5 text-zinc-300 font-medium">
                <HardDrive className="w-3.5 h-3.5 text-twitch-400" />
                Хранилище клипов
              </span>
              <span className="text-zinc-400">{usagePct.toFixed(0)}%</span>
            </div>
            <div className="w-full h-1.5 rounded-full bg-surface-700 overflow-hidden">
              <div
                className={`h-full rounded-full transition-all ${
                  usagePct > 90 ? 'bg-red-500' : usagePct > 70 ? 'bg-amber-400' : 'bg-twitch-500'
                }`}
                style={{ width: `${Math.min(100, usagePct)}%` }}
              />
            </div>
            {overview && (
              <div className="text-[11px] text-zinc-400 flex justify-between">
                <span>{formatBytes(overview.storage.total_used_bytes)}</span>
                <span>из {formatBytes(overview.storage.limit_bytes)}</span>
              </div>
            )}
          </div>

          <div className="text-[11px] text-zinc-500 leading-relaxed">
            Клипы сохраняются во внутреннее хранилище и скачиваются на ПК только по кнопке.
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 min-w-0 overflow-y-auto">
        <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8">{children}</div>
      </main>
    </div>
  )
}
