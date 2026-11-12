import type { JsonValue } from '../../api/chatFrames'
import { SHARING_LABEL } from '../../patterns/sharing'
import { readerUrl } from './artifactTarget'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

export interface ArtifactResultItem {
  id: string
  version: number
  url: string
  title: string
  created: boolean
  visibility?: string
  audience?: string
}

export const SERVERS: readonly string[] = ['mcp__agnes__', 'mcp__agnes-foundation__', 'mcp__host__']
const RESULT_TOOLS: readonly string[] = ['artifact_create', 'artifact_update']
const READER_PATH = /^https?:\/\/[^/]+\/p\/[A-Za-z0-9_-]+\/?$/

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value ? value : undefined

export const bareName = (tool: string): string => tool.split('__').pop() ?? tool

export const artifactResultOf = (part: ToolPart, origin: string): ArtifactResultItem | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  const tool = bareName(part.tool)
  if (!RESULT_TOOLS.includes(tool)) return null
  const out: JsonValue = unwrapped(part.result)
  if (!isRecord(out)) return null
  const raw = text(out.url)
  const url = raw && READER_PATH.test(raw) ? readerUrl(raw, origin).replace(/\/+$/, '') : ''
  const created = tool === 'artifact_create'
  const id = created ? out.id : out.artifact_id
  const version = created ? out.head_version : out.number
  if (!url || typeof id !== 'string' || !id) return null
  if (typeof version !== 'number' || !Number.isInteger(version) || version < 1) return null
  return {
    id,
    version,
    url,
    title: text(out.title) ?? text(part.args.title) ?? 'Untitled artifact',
    created,
    visibility: text(out.visibility),
    audience: text(out.instance_audience),
  }
}

export const audienceLabel = (item: ArtifactResultItem): string => {
  if (item.visibility === 'public') return SHARING_LABEL.public
  if (item.created && item.audience !== 'everyone') return SHARING_LABEL.private
  return ''
}

export type Lifecycle = 'live' | 'undone' | 'gone'

export const resultMeta = (item: ArtifactResultItem, lifecycle: Lifecycle): string => {
  if (lifecycle === 'undone') return 'Moved to the trash'
  if (lifecycle === 'gone') return 'No longer available'
  return [item.created ? 'New artifact' : `Version ${item.version}`, audienceLabel(item)]
    .filter(Boolean)
    .join(' · ')
}

export const TRASH_ERROR = 'Could not move it to the trash. Try again, or delete it from Artifacts.'
export const RESTORE_ERROR = 'Could not restore it. Try again from Artifacts, Trash.'
