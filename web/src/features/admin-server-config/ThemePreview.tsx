import { useEffect, useRef } from 'react'
import type { SettingsView, SettingValue } from '../../patterns/settingsParts'

const NAMES: Record<string, string> = {
  paper: 'Paper',
  blue: 'Blue',
  navy: 'Navy',
  dark: 'Dark',
}

/**
 * Picking a colour theme previews it on this page right away, with the real colours, until it
 * is saved or undone. "Auto" follows each person's own light or dark setting, so it isn't
 * previewed. The page's own theme comes back as soon as the choice matches what's saved.
 */
export function ThemePreview({ view, saved }: { view: SettingsView; saved: SettingValue }) {
  const chosen = typeof view('instance.theme') === 'string' ? String(view('instance.theme')) : ''
  const previewing = !!chosen && chosen !== saved && chosen !== 'auto' && !!NAMES[chosen]
  const savedNow = useRef(saved)
  savedNow.current = saved
  useEffect(() => {
    if (!previewing) return
    const root = document.documentElement
    const before = root.getAttribute('data-theme')
    const variant = root.getAttribute('data-theme-variant')
    root.setAttribute('data-theme', chosen)
    root.removeAttribute('data-theme-variant')
    return () => {
      // Just saved: keep what's now everyone's theme. Undone or left: back to how it was.
      if (savedNow.current === chosen) return
      if (before === null) root.removeAttribute('data-theme')
      else root.setAttribute('data-theme', before)
      if (variant !== null) root.setAttribute('data-theme-variant', variant)
    }
  }, [previewing, chosen])
  if (chosen === 'auto' && chosen !== saved)
    return (
      <p className="settings__hint" role="status">
        Auto follows each person's own light or dark setting, so there's nothing to preview here.
      </p>
    )
  if (!previewing) return null
  return (
    <p className="settings__hint" role="status">
      Previewing <strong>{NAMES[chosen]}</strong> on this page. Save to apply it for everyone, or
      undo to go back.
    </p>
  )
}
