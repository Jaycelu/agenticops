import { ref } from 'vue'

export type ThemeMode = 'light' | 'dark'

const STORAGE_KEY = 'agenticops-theme'

function detectInitialTheme(): ThemeMode {
  if (typeof window === 'undefined') return 'light'
  const stored = window.localStorage.getItem(STORAGE_KEY)
  if (stored === 'light' || stored === 'dark') return stored
  const attr = document.documentElement.dataset.theme
  if (attr === 'light' || attr === 'dark') return attr
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export const currentTheme = ref<ThemeMode>('light')

export function applyTheme(mode: ThemeMode, persist = true): void {
  currentTheme.value = mode
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = mode
  }
  if (persist && typeof window !== 'undefined') {
    window.localStorage.setItem(STORAGE_KEY, mode)
  }
}

export function initTheme(): ThemeMode {
  const mode = detectInitialTheme()
  applyTheme(mode, false)
  return mode
}

export function toggleTheme(): ThemeMode {
  const next: ThemeMode = currentTheme.value === 'dark' ? 'light' : 'dark'
  applyTheme(next, true)
  return next
}
