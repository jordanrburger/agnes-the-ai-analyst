import { readBootstrap } from '../../bootstrap'

let seen: string | null = null
let on = false

export function mcpDisplayNamesOn(): boolean {
  if (typeof document === 'undefined') return false
  const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (text === seen) return on
  seen = text
  try {
    on = readBootstrap().switches?.mcp_display_names === true
  } catch {
    on = false
  }
  return on
}

export const DISPLAY_NAME_MAX = 120

export function sourceLabel(source: {
  id: string
  name?: string | null
  display_name?: string | null
}): string {
  const own = mcpDisplayNamesOn() ? source.display_name?.trim() : ''
  return own || source.name || source.id
}
