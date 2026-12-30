export type AccentPreset =
  | 'lavender'
  | 'twitch'
  | 'ocean'
  | 'mint'
  | 'rose'
  | 'amber'
  | 'coral'
  | 'teal'
  | 'custom'

export type SurfacePreset =
  | 'velvet'
  | 'charcoal'
  | 'nord'
  | 'espresso'
  | 'indigo'
  | 'daylight'

export interface ThemePreferences {
  accent: AccentPreset
  customAccentHex: string
  surface: SurfacePreset
  compactGrid: boolean
  snowEnabled: boolean
}

const STORAGE_KEY = 'clipforge_theme_prefs_v2'

export const ACCENT_PRESETS: Record<
  Exclude<AccentPreset, 'custom'>,
  { label: string; hex: string }
> = {
  lavender: { label: 'Мягкая лаванда', hex: '#8B7CF6' },
  twitch: { label: 'Twitch Фиолетовый', hex: '#9146FF' },
  ocean: { label: 'Океанский синий', hex: '#4B8BF5' },
  mint: { label: 'Мятный', hex: '#2BB68A' },
  teal: { label: 'Бирюзовый', hex: '#26A6B5' },
  rose: { label: 'Нежно-розовый', hex: '#E06C9F' },
  amber: { label: 'Тёплый янтарь', hex: '#E59A3C' },
  coral: { label: 'Коралловый', hex: '#E86F5C' },
}

export interface SurfacePalette {
  label: string
  desc: string
  isLight: boolean
  previewHex: string
  s950: string
  s900: string
  s850: string
  s800: string
  s700: string
  textMain: string
  textMuted: string
}

export const SURFACE_PRESETS: Record<SurfacePreset, SurfacePalette> = {
  velvet: {
    label: 'Бархатная ночь',
    desc: 'Мягкий графит, бережёт глаза',
    isLight: false,
    previewHex: '#12151d',
    s950: '16 18 25',
    s900: '22 25 34',
    s850: '28 32 43',
    s800: '35 40 53',
    s700: '48 55 72',
    textMain: '232 235 242',
    textMuted: '148 156 175',
  },
  charcoal: {
    label: 'Матовый уголь',
    desc: 'Нейтральный серый без синевы',
    isLight: false,
    previewHex: '#18181b',
    s950: '20 20 23',
    s900: '27 27 31',
    s850: '34 34 39',
    s800: '42 42 48',
    s700: '58 58 66',
    textMain: '235 235 238',
    textMuted: '154 154 164',
  },
  nord: {
    label: 'Nord Фрост',
    desc: 'Спокойная скандинавская палитра',
    isLight: false,
    previewHex: '#242936',
    s950: '28 33 43',
    s900: '36 42 54',
    s850: '44 51 66',
    s800: '52 60 77',
    s700: '67 76 94',
    textMain: '236 239 244',
    textMuted: '163 175 194',
  },
  espresso: {
    label: 'Тёплый эспрессо',
    desc: 'Уютная ночная тема без синего света',
    isLight: false,
    previewHex: '#1d1916',
    s950: '22 19 17',
    s900: '30 26 23',
    s850: '39 33 29',
    s800: '49 42 37',
    s700: '68 58 51',
    textMain: '238 232 226',
    textMuted: '168 156 146',
  },
  indigo: {
    label: 'Космический индиго',
    desc: 'Мягкий тёмно-фиолетовый оттенок',
    isLight: false,
    previewHex: '#151324',
    s950: '16 14 27',
    s900: '22 20 38',
    s850: '29 26 49',
    s800: '37 33 61',
    s700: '52 47 84',
    textMain: '235 233 245',
    textMuted: '156 151 182',
  },
  daylight: {
    label: 'Мягкий дневной',
    desc: 'Спокойная светлая без ослепления',
    isLight: true,
    previewHex: '#eef1f6',
    s950: '236 239 245',
    s900: '246 248 252',
    s850: '255 255 255',
    s800: '229 233 240',
    s700: '205 212 224',
    textMain: '26 32 44',
    textMuted: '92 103 122',
  },
}

function hexToRgbTuple(hex: string): [number, number, number] {
  const clean = hex.replace('#', '').trim()
  const full =
    clean.length === 3
      ? clean
          .split('')
          .map((c) => c + c)
          .join('')
      : clean
  const num = parseInt(full, 16)
  if (Number.isNaN(num)) return [139, 124, 246]
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255]
}

function clampChannel(v: number): number {
  return Math.max(0, Math.min(255, Math.round(v)))
}

function buildAccentShades(hex: string): { c400: string; c500: string; c600: string } {
  const [r, g, b] = hexToRgbTuple(hex)
  const lighter = [
    clampChannel(r + (255 - r) * 0.25),
    clampChannel(g + (255 - g) * 0.25),
    clampChannel(b + (255 - b) * 0.25),
  ]
  const darker = [clampChannel(r * 0.82), clampChannel(g * 0.82), clampChannel(b * 0.82)]
  return {
    c400: lighter.join(' '),
    c500: `${r} ${g} ${b}`,
    c600: darker.join(' '),
  }
}

export function getThemePreferences(): ThemePreferences {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ThemePreferences>
      return {
        accent:
          parsed.accent && (parsed.accent === 'custom' || parsed.accent in ACCENT_PRESETS)
            ? parsed.accent
            : 'lavender',
        customAccentHex: parsed.customAccentHex || '#8B7CF6',
        surface: parsed.surface && parsed.surface in SURFACE_PRESETS ? parsed.surface : 'velvet',
        compactGrid: Boolean(parsed.compactGrid),
        snowEnabled: Boolean(parsed.snowEnabled),
      }
    }
  } catch {
    // ignore
  }
  return {
    accent: 'lavender',
    customAccentHex: '#8B7CF6',
    surface: 'velvet',
    compactGrid: false,
    snowEnabled: false,
  }
}

export function saveAndApplyThemePreferences(prefs: ThemePreferences): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs))
  } catch {
    // ignore
  }
  applyThemePreferences(prefs)
}

export function applyThemePreferences(prefs: ThemePreferences): void {
  const root = document.documentElement
  const accentHex =
    prefs.accent === 'custom'
      ? prefs.customAccentHex
      : (ACCENT_PRESETS[prefs.accent] || ACCENT_PRESETS.lavender).hex

  const shades = buildAccentShades(accentHex)
  const surf = SURFACE_PRESETS[prefs.surface] || SURFACE_PRESETS.velvet

  root.style.setProperty('--accent-400', shades.c400)
  root.style.setProperty('--accent-500', shades.c500)
  root.style.setProperty('--accent-600', shades.c600)

  root.style.setProperty('--surface-950', surf.s950)
  root.style.setProperty('--surface-900', surf.s900)
  root.style.setProperty('--surface-850', surf.s850)
  root.style.setProperty('--surface-800', surf.s800)
  root.style.setProperty('--surface-700', surf.s700)
  root.style.setProperty('--text-main', surf.textMain)
  root.style.setProperty('--text-muted', surf.textMuted)

  if (surf.isLight) {
    root.classList.remove('dark')
    root.classList.add('light-theme')
  } else {
    root.classList.add('dark')
    root.classList.remove('light-theme')
  }
}
