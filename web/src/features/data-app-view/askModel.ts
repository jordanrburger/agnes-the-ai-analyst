import type { AskContext } from '../../patterns/askContext'
import type { DecisionCard } from '../chat/model'
import { ROOT_TAB } from './model'
import { currentBrand } from '../../brand'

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
  readOnly?: boolean
}

export const ASK_READ_ONLY_REASON =
  "This conversation can't continue. Start a new conversation to keep asking about this app."

export const askPlaceholder = (brand: string, about?: string | null): string =>
  `Ask ${brand} about ${about || 'this app'}…`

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

export function askedTab(tab: AskTab | null, pageKnown: boolean): AskTab | null {
  return pageKnown ? tab : null
}

export function askAvailability({
  accessStatus,
  accessFailed,
  settingsHref,
  brand = currentBrand().full,
  canManage = true,
  readOnly = false,
}: AskAvailabilityInput): AskAvailability {
  const settings = { href: settingsHref, label: 'App settings' }
  if (accessStatus === 'ready')
    return readOnly
      ? { enabled: false, reason: ASK_READ_ONLY_REASON, link: null }
      : { enabled: true }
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

export type Waiting = 'question' | 'approval' | null

export function waitingOn(cards: readonly DecisionCard[]): Waiting {
  const open = cards.filter((card) => card.decision === null)
  if (open.some((card) => card.kind === 'question')) return 'question'
  return open.length > 0 ? 'approval' : null
}

export function typedAnswer(
  cards: readonly DecisionCard[],
  text: string,
): { requestId: string; answers: Record<string, string> } | null {
  const card = cards.find((one) => one.kind === 'question' && one.decision === null)
  if (!card || card.kind !== 'question' || card.questions.length !== 1 || !text.trim()) return null
  return { requestId: card.requestId, answers: { [card.questions[0]!.question]: text.trim() } }
}

export function canTypeAnswer(cards: readonly DecisionCard[]): boolean {
  return typedAnswer(cards, '-') !== null
}

export const WAITING_PLACEHOLDER: Record<Exclude<Waiting, null>, string> = {
  question: 'Answer the question above, or type your own answer…',
  approval: 'Waiting for your OK above…',
}

export const QUESTIONS_PLACEHOLDER = 'Answer the questions above…'

export function starterQuestions(appName: string, tabs: readonly AskTab[]): string[] {
  const pages = tabs.filter((tab) => tab.id !== ROOT_TAB).slice(0, 2)
  return [
    `What needs my attention in ${appName} today?`,
    ...pages.map((tab) => `What changed on ${tab.label} this week?`),
    'Summarise what this page shows',
  ].slice(0, 3)
}
