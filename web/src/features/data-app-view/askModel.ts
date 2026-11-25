import type { AskContext } from '../../patterns/askContext'
import { ROOT_TAB } from './model'

export interface AskTab {
  id: string
  label: string
}

export type AskAvailability =
  | { enabled: true }
  | { enabled: false; reason: string; link: { href: string; label: string } | null }

export interface AskAvailabilityInput {
  accessStatus: string | undefined
  accessFailed: boolean
  settingsHref: string
  brand?: string
  canManage?: boolean
}

export const askPlaceholder = (brand: string): string => `Ask ${brand} about this app…`

export function appAskContext(slug: string, appName: string, tab: AskTab | null): AskContext {
  const named = tab && tab.id !== ROOT_TAB ? tab : null
  return {
    kind: 'data_app',
    id: named ? `${slug}/${named.id}` : slug,
    label: named ? `${appName} — ${named.label}` : appName,
  }
}

export function askTabId(tab: AskTab | null): string | null {
  return tab && tab.id !== ROOT_TAB ? tab.id : null
}

export function askAvailability({
  accessStatus,
  accessFailed,
  settingsHref,
  brand = 'Agnes',
  canManage = true,
}: AskAvailabilityInput): AskAvailability {
  const settings = { href: settingsHref, label: 'App settings' }
  if (accessStatus === 'ready') return { enabled: true }
  if (accessFailed) {
    return {
      enabled: false,
      reason: `${brand} could not check whether agents may read this app. Reload the page to try again.`,
      link: null,
    }
  }
  if (!canManage && accessStatus !== undefined) {
    return {
      enabled: false,
      reason: `${brand} can't answer questions about this app yet. Ask its owner to set up agent access.`,
      link: null,
    }
  }
  switch (accessStatus) {
    case undefined:
      return { enabled: false, reason: 'Checking whether agents may read this app…', link: null }
    case 'needs_description':
      return {
        enabled: false,
        reason: "The app's description for agents needs fixing in the app settings first.",
        link: settings,
      }
    case 'needs_sync':
      return {
        enabled: false,
        reason: "Sync the app's description for agents in the app settings first.",
        link: settings,
      }
    default:
      return {
        enabled: false,
        reason: 'Allow agents to read this app in the app settings first.',
        link: settings,
      }
  }
}

const FOLLOW_UPS: readonly string[] = [
  'What is driving that?',
  'Break that down by entity',
  'What should I do about it?',
  'How does that compare to last period?',
]

export function followUpSuggestion(answered: number): string {
  return FOLLOW_UPS[Math.max(0, answered - 1) % FOLLOW_UPS.length] ?? FOLLOW_UPS[0]!
}
