import { useCallback, useEffect, useState } from 'react'
import { Sparkles, X } from 'lucide-react'
import type { AppSettings, DashboardOverview, NavTab } from './types'
import { api } from './api/client'
import { Layout } from './components/Layout'
import { SnowOverlay } from './components/SnowOverlay'
import { ClipsLibraryPage } from './pages/ClipsLibraryPage'
import { DashboardPage } from './pages/DashboardPage'
import { SettingsPage } from './pages/SettingsPage'
import { StreamersPage } from './pages/StreamersPage'
import { VodAnalysisPage } from './pages/VodAnalysisPage'

import { getThemePreferences } from './utils/theme'

export function App() {
  const [activeTab, setActiveTab] = useState<NavTab>('clips')
  const [overview, setOverview] = useState<DashboardOverview | null>(null)
  const [appSettings, setAppSettings] = useState<AppSettings | null>(null)
  const [hideOnboarding, setHideOnboarding] = useState(false)
  const [vodPreselectStreamer, setVodPreselectStreamer] = useState<number | null>(null)
  const [snowEnabled, setSnowEnabled] = useState<boolean>(() => getThemePreferences().snowEnabled)

  const refreshOverview = useCallback(async () => {
    try {
      const [data, cfg] = await Promise.all([
        api.getDashboardOverview(),
        api.getSettings(),
      ])
      setOverview(data)
      setAppSettings(cfg)
    } catch {
      // ignore transient backend startup polling
    }
  }, [])

  useEffect(() => {
    void refreshOverview()
    const timer = setInterval(() => void refreshOverview(), 5000)
    return () => clearInterval(timer)
  }, [refreshOverview])

  const handleOpenStreamerVods = (streamerId: number) => {
    setVodPreselectStreamer(streamerId)
    setActiveTab('vods')
  }

  const needsSetup =
    appSettings !== null && !appSettings.has_llm_api_key && !hideOnboarding && activeTab !== 'settings'

  return (
    <>
      <SnowOverlay enabled={snowEnabled} />
      <Layout activeTab={activeTab} onTabChange={setActiveTab} overview={overview}>
      {needsSetup && (
        <div className="mb-5 rounded-2xl bg-gradient-to-r from-twitch-600/25 via-indigo-600/15 to-surface-900 border border-twitch-500/40 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="flex items-start gap-3">
            <Sparkles className="w-5 h-5 text-twitch-400 shrink-0 mt-0.5" />
            <div>
              <div className="text-sm font-semibold text-white">
                Быстрый старт: подключите нейросеть за 1 минуту
              </div>
              <div className="text-xs text-zinc-300 mt-0.5">
                Укажите бесплатный ключ Google Gemini, OpenAI или локальную Ollama во вкладке «Настройки», чтобы бот начал находить хайлайты и споры.
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setActiveTab('settings')}
              className="px-4 py-2 rounded-xl bg-twitch-600 hover:bg-twitch-500 text-white text-xs font-semibold"
            >
              Открыть Настройки
            </button>
            <button
              type="button"
              onClick={() => setHideOnboarding(true)}
              className="p-1.5 rounded-lg text-zinc-400 hover:text-white"
              title="Скрыть подсказку"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}

      {activeTab === 'clips' && <ClipsLibraryPage onMutateClips={() => void refreshOverview()} />}
      {activeTab === 'dashboard' && (
        <DashboardPage overview={overview} onRefresh={refreshOverview} />
      )}
      {activeTab === 'streamers' && (
        <StreamersPage
          onOpenStreamerVods={handleOpenStreamerVods}
          onChanged={() => void refreshOverview()}
        />
      )}
      {activeTab === 'vods' && (
        <VodAnalysisPage
          initialStreamerId={vodPreselectStreamer}
          onJobStarted={() => void refreshOverview()}
        />
      )}
      {activeTab === 'settings' && (
        <SettingsPage
          onSaved={() => void refreshOverview()}
          onThemeChange={(prefs) => setSnowEnabled(prefs.snowEnabled)}
        />
      )}
    </Layout>
    </>
  )
}

export default App
