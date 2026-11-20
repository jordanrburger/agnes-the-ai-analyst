import type { WorkingCopy } from '../../api/chatFrames'

export const PROPOSE_PARAM = 'propose'
export const WORKFLOW_FRAME_READY_MESSAGE = 'agnes:workflow-frame-ready'
export const WORKFLOW_WORKING_COPY_MESSAGE = 'agnes:workflow-working-copy'
export const WORKFLOW_PROPOSED_MESSAGE = 'agnes:workflow-proposed'
export const WORKING_COPY_MAX_BYTES = 256 * 1024
export const PROPOSED_OPS_MAX = 500
export const WORKING_COPY_WAIT_MS = 3_000

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export function proposeChatSrc(artifactId: string, question?: string | null): string {
  const params = new URLSearchParams({ embedded: '1', workflow: artifactId, [PROPOSE_PARAM]: '1' })
  if (question) params.set('q', question)
  return `/chat?${params.toString()}`
}

export function workingCopyFrom(data: unknown, artifactId: string): WorkingCopy | null {
  if (!isRecord(data) || data.type !== WORKFLOW_WORKING_COPY_MESSAGE) return null
  if (data.artifactId !== artifactId) return null
  const { baseVersion, yaml } = data
  if (typeof baseVersion !== 'number' || !Number.isInteger(baseVersion) || baseVersion < 1)
    return null
  if (typeof yaml !== 'string' || !yaml.trim() || yaml.length > WORKING_COPY_MAX_BYTES) return null
  if (new TextEncoder().encode(yaml).length > WORKING_COPY_MAX_BYTES) return null
  return { artifact_id: artifactId, base_version: baseVersion, yaml }
}

export function proposedOps(value: unknown): Record<string, unknown>[] | null {
  if (!Array.isArray(value) || value.length === 0 || value.length > PROPOSED_OPS_MAX) return null
  const ops: unknown[] = value
  return ops.every(isRecord) ? ops : null
}
