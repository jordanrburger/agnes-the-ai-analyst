import { authHeaderFrom } from '../artifacts-filters/watchChannelApi'
import type { Webhook, WebhookCreate } from './api'
import { pluralWord } from '../../patterns/pluralize'

export const WEBHOOK_EVENTS = [
  { value: 'version', title: 'New version', description: 'A new version was published.' },
  {
    value: 'comment',
    title: 'Comment',
    description: 'Someone commented — on a passage or on the whole document.',
  },
  { value: 'read', title: 'Read', description: 'Someone opened it.' },
  {
    value: 'expiry',
    title: 'Expiry',
    description: 'It is about to expire, or has expired — timed by the reminder under Lifecycle.',
  },
  {
    value: 'final',
    title: 'Marked as final',
    description: 'The current published version was marked as final. Later edits remain possible.',
  },
  {
    value: 'engagement',
    title: 'Visit ended',
    description:
      'A measured visit to the public link ended, with its UTM label, active time and scroll depth.',
  },
  {
    value: 'certification',
    title: 'Certified query certified again',
    description: 'Fires when a certified query this artifact uses is certified again.',
  },
] as const

export type WebhookEvent = (typeof WEBHOOK_EVENTS)[number]['value']

export const DEFAULT_WEBHOOK_EVENTS: Record<WebhookEvent, boolean> = {
  version: true,
  comment: true,
  read: false,
  expiry: false,
  final: false,
  engagement: false,
  certification: false,
}

export interface WebhookForm {
  url: string
  headerName: string
  headerValue: string
  events: Record<WebhookEvent, boolean>
}

export const emptyWebhookForm = (): WebhookForm => ({
  url: '',
  headerName: '',
  headerValue: '',
  events: { ...DEFAULT_WEBHOOK_EVENTS },
})

export function webhookBody(form: WebhookForm, finalEventsEnabled = false): WebhookCreate {
  const url = form.url.trim()
  if (!url) throw new Error("Enter the receiver's URL first.")
  if (form.events.final && !finalEventsEnabled)
    throw new Error('Marked as final events are unavailable. Reload before adding this webhook.')
  const events = WEBHOOK_EVENTS.map((e) => e.value).filter((e) => form.events[e])
  if (events.length === 0) throw new Error('Pick at least one event.')
  return { url, events, auth_header: authHeaderFrom(form.headerName, form.headerValue) }
}

export function failureText(webhook: Webhook): string | null {
  const failures = webhook.failures ?? 0
  if (failures <= 0) return null
  return `${failures} failed ${pluralWord(failures, 'delivery', 'deliveries')} in a row`
}
