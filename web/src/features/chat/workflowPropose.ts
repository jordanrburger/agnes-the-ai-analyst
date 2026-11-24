import type { WorkingCopy } from '../../api/chatFrames'

export const PROPOSE_PARAM = 'propose'
export const FRESH_PARAM = 'fresh'
export const EARLIER_PARAM = 'earlier'
export const WORKFLOW_FRAME_READY_MESSAGE = 'agnes:workflow-frame-ready'
export const WORKFLOW_WORKING_COPY_MESSAGE = 'agnes:workflow-working-copy'
export const WORKFLOW_PROPOSED_MESSAGE = 'agnes:workflow-proposed'
export const WORKFLOW_SESSIONS_MESSAGE = 'agnes:workflow-designer-sessions'
export const WORKFLOW_FIRST_ASK_MESSAGE = 'agnes:workflow-first-ask'
export const FIRST_ASK_MAX_CHARS = 4000
export const WORKING_COPY_MAX_BYTES = 256 * 1024
export const PROPOSED_OPS_MAX = 500
export const WORKING_COPY_WAIT_MS = 3_000
const STEP_NAME = /^[a-z][a-z0-9_]{0,31}$/

export type DesignerConversation = 'current' | 'new' | 'earlier'

export class WorkingCopyMissing extends Error {
  constructor() {
    super('The diagram’s unsaved changes could not be read, so nothing was sent.')
  }
}

export interface DesignerSessions {
  earlier: boolean
  viewing: 'current' | 'earlier'
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export function tellParent(message: Record<string, unknown>) {
  if (window.parent === window) return
  try {
    window.parent.postMessage(message, window.location.origin)
  } catch {
    return
  }
}

export function proposeChatSrc(
  artifactId: string,
  question?: string | null,
  conversation: DesignerConversation = 'current',
): string {
  const params = new URLSearchParams({ embedded: '1', workflow: artifactId, [PROPOSE_PARAM]: '1' })
  if (conversation === 'new') params.set(FRESH_PARAM, '1')
  if (conversation === 'earlier') params.set(EARLIER_PARAM, '1')
  if (question) params.set('q', question)
  return `/chat?${params.toString()}`
}

export function designerSessionsOf(
  message: Record<string, unknown>,
  artifactId: string,
): DesignerSessions | null {
  if (message.type !== WORKFLOW_SESSIONS_MESSAGE || message.artifactId !== artifactId) return null
  if (typeof message.earlier !== 'boolean') return null
  if (message.viewing !== 'current' && message.viewing !== 'earlier') return null
  return { earlier: message.earlier, viewing: message.viewing }
}

export function workingCopyFrom(data: unknown, artifactId: string): WorkingCopy | null {
  if (!isRecord(data) || data.type !== WORKFLOW_WORKING_COPY_MESSAGE) return null
  if (data.artifactId !== artifactId) return null
  const { baseVersion, yaml } = data
  if (typeof baseVersion !== 'number' || !Number.isInteger(baseVersion) || baseVersion < 1)
    return null
  if (typeof yaml !== 'string' || !yaml.trim() || yaml.length > WORKING_COPY_MAX_BYTES) return null
  if (new TextEncoder().encode(yaml).length > WORKING_COPY_MAX_BYTES) return null
  const copy: WorkingCopy = { artifact_id: artifactId, base_version: baseVersion, yaml }
  const { selectedStep } = data
  if (typeof selectedStep === 'string' && STEP_NAME.test(selectedStep))
    copy.selected_step = selectedStep
  return copy
}

export function firstAskFrom(data: unknown, artifactId: string): string | null {
  if (!isRecord(data) || data.type !== WORKFLOW_FIRST_ASK_MESSAGE) return null
  if (data.artifactId !== artifactId) return null
  const { text } = data
  if (typeof text !== 'string' || !text.trim() || text.length > FIRST_ASK_MAX_CHARS) return null
  return text
}

export function proposedOps(value: unknown): Record<string, unknown>[] | null {
  if (!Array.isArray(value) || value.length === 0 || value.length > PROPOSED_OPS_MAX) return null
  const ops: unknown[] = value
  return ops.every(isRecord) ? ops : null
}
