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
] as const

export type WebhookEvent = (typeof WEBHOOK_EVENTS)[number]['value']

export const DEFAULT_WEBHOOK_EVENTS: Record<WebhookEvent, boolean> = {
  version: true,
  comment: true,
  read: false,
  expiry: false,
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

export function webhookBody(form: WebhookForm): WebhookCreate {
  const url = form.url.trim()
  if (!url) throw new Error("Enter the receiver's URL first.")
  const events = WEBHOOK_EVENTS.map((e) => e.value).filter((e) => form.events[e])
  if (events.length === 0) throw new Error('Pick at least one event.')
  return { url, events, auth_header: authHeaderFrom(form.headerName, form.headerValue) }
}

export function failureText(webhook: Webhook): string | null {
  const failures = webhook.failures ?? 0
  if (failures <= 0) return null
  return `${failures} failed ${pluralWord(failures, 'delivery', 'deliveries')} in a row`
}
