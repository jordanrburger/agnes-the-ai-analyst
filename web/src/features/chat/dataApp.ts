import type { DataAppDirective, JsonValue } from '../../api/chatFrames'
import type { MessagePart } from './model'
import { unwrapped } from './toolText'

const PREVIEW_TOOLS: ReadonlySet<string> = new Set([
  'agnes_data_app_preview',
  'agnes_data_app_refresh',
  'agnes_data_app_close',
  'agnes_data_app_credentials',
])

const ERROR_MAX_CHARS = 600
export const PREVIEW_UNAVAILABLE = 'Preview unavailable.'

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const bareToolName = (tool: string): string => tool.split('__').pop() ?? tool

export const isPreviewTool = (tool: string | null | undefined): boolean =>
  !!tool && PREVIEW_TOOLS.has(bareToolName(tool))

export const isCredentialsTool = (tool: string): boolean =>
  bareToolName(tool) === 'agnes_data_app_credentials'

const text = (value: JsonValue | undefined): string | null =>
  typeof value === 'string' && value ? value : null

export const directiveOf = (result: JsonValue | undefined): DataAppDirective | null => {
  if (result === undefined || result === null) return null
  const value = unwrapped(result)
  if (!isRecord(value)) return null
  const slug = text(value.slug) ?? ''
  switch (value.render) {
    case 'data_app_preview':
      return { render: 'data_app_preview', slug, url: text(value.url) }
    case 'data_app_preview_refresh':
      return { render: 'data_app_preview_refresh', slug }
    case 'data_app_preview_close':
      return { render: 'data_app_preview_close', slug }
    case 'data_app_credentials':
      return {
        render: 'data_app_credentials',
        slug,
        url: text(value.url),
        password: text(value.password),
      }
    default:
      return null
  }
}

export const previewErrorMessage = (result: JsonValue | undefined): string => {
  if (result === undefined || result === null) return PREVIEW_UNAVAILABLE
  const value = unwrapped(result)
  if (isRecord(value)) {
    return text(value.message) ?? (value.error ? String(value.error) : PREVIEW_UNAVAILABLE)
  }
  if (typeof value === 'string' && value.trim()) {
    const trimmed = value.trim()
    return trimmed.length > ERROR_MAX_CHARS ? `${trimmed.slice(0, ERROR_MAX_CHARS)}…` : trimmed
  }
  return PREVIEW_UNAVAILABLE
}

export const sameOriginUrl = (url: string, origin: string): string | null => {
  try {
    const parsed = new URL(url, origin)
    return parsed.origin === origin ? parsed.href : null
  } catch {
    return null
  }
}

export const linkable = (url: string | null | undefined, origin: string): string | null => {
  if (!url) return null
  try {
    const parsed = new URL(url, origin)
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : null
  } catch {
    return null
  }
}

export interface AnswerDataApp {
  slug: string
  name: string
  url: string | null
  password: string | null
  status: string | null
}

const STATUS: Readonly<Record<string, string>> = {
  data_app_preview: 'Preview opened',
  data_app_preview_refresh: 'Preview refreshed',
  data_app_preview_close: 'Preview closed',
}

export const appNameOf = (slug: string): string => {
  const words = slug.replace(/[-_]+/g, ' ').trim()
  return words ? `${words.charAt(0).toUpperCase()}${words.slice(1)}` : 'Data app'
}

export const dataAppsOf = (parts: readonly MessagePart[]): AnswerDataApp[] => {
  const apps = new Map<string, AnswerDataApp>()
  for (const part of parts) {
    if (part.type !== 'tool' || !isPreviewTool(part.tool) || part.result === undefined) continue
    const directive = directiveOf(part.result)
    if (!directive) continue
    const app = apps.get(directive.slug) ?? {
      slug: directive.slug,
      name: appNameOf(directive.slug),
      url: null,
      password: null,
      status: null,
    }
    if (directive.render === 'data_app_credentials') {
      apps.set(directive.slug, {
        ...app,
        url: app.url ?? directive.url ?? null,
        password: directive.password ?? app.password,
      })
    } else {
      apps.set(directive.slug, {
        ...app,
        url: (directive.render === 'data_app_preview' ? directive.url : null) ?? app.url,
        status: STATUS[directive.render] ?? app.status,
      })
    }
  }
  return [...apps.values()]
}
