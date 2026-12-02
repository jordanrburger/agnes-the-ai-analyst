import type { NavPin, NavPinTarget } from './types'

export const NAV_PINS_KEY = ['nav-pins'] as const
export const ROOT_TAB_ID = '_root'

export function pinLabel(pin: NavPin): string {
  if (pin.kind === 'app_tab') return `${pin.app_name} · ${pin.tab_label ?? pin.tab_id ?? ''}`
  return pin.app_name
}

export function findPin(pins: readonly NavPin[], target: NavPinTarget): NavPin | undefined {
  const tab = target.kind === 'app_tab' ? (target.tab_id ?? null) : null
  return pins.find(
    (pin) => pin.kind === target.kind && pin.app_slug === target.app_slug && pin.tab_id === tab,
  )
}

export function pinIsActive(pin: NavPin, pathname: string, searchStr: string): boolean {
  const [path = ''] = pin.href.split('?')
  if (pathname !== path) return false
  const current = new URLSearchParams(searchStr).get('tab')
  if (pin.kind === 'app_tab') return current === pin.tab_id
  return current === null || current === '' || current === ROOT_TAB_ID
}

export function limitReason(pins: readonly NavPin[], limit: number): string | undefined {
  return pins.length >= limit
    ? `You can pin up to ${limit} items. Unpin one to add another.`
    : undefined
}
