import type { OverviewTab } from './types'

export function tabHref(
  slug: string,
  tab: OverviewTab,
  pins: { model_id?: string; from_chat?: string },
): string {
  const model = pins.model_id ? `&model_id=${encodeURIComponent(pins.model_id)}` : ''
  const chat = pins.from_chat ? `&from_chat=${encodeURIComponent(pins.from_chat)}` : ''
  return `/semantic-layer/${encodeURIComponent(slug)}?tab=${tab}${model}${chat}`
}

export function crossHref(slug: string, tab: OverviewTab, q: string, modelId?: string): string {
  const model = modelId ? `&model_id=${encodeURIComponent(modelId)}` : ''
  return `/semantic-layer/${encodeURIComponent(slug)}?tab=${tab}&q=${encodeURIComponent(q)}${model}`
}

export function objectHref(slug: string, type: string, name: string, modelId?: string): string {
  const model = modelId ? `?model_id=${encodeURIComponent(modelId)}` : ''
  return `/semantic-layer/${encodeURIComponent(slug)}/${type}:${encodeURIComponent(name)}${model}`
}

const CHAT_SESSION = /^[A-Za-z0-9_-]{1,128}$/

export function chatSessionId(raw: unknown): string | undefined {
  return typeof raw === 'string' && CHAT_SESSION.test(raw) ? raw : undefined
}
