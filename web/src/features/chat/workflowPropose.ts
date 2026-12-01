import type { WorkingCopy } from '../../api/chatFrames'

export const PROPOSE_PARAM = 'propose'
export const CLEAR_COMMAND = '/clear'
export const WORKFLOW_FRAME_READY_MESSAGE = 'agnes:workflow-frame-ready'
export const WORKFLOW_WORKING_COPY_MESSAGE = 'agnes:workflow-working-copy'
export const WORKFLOW_PROPOSED_MESSAGE = 'agnes:workflow-proposed'
export const WORKFLOW_CONVERSATION_MESSAGE = 'agnes:workflow-designer-conversation'
export const WORKFLOW_START_OVER_MESSAGE = 'agnes:workflow-designer-start-over'
export const WORKFLOW_ASK_MESSAGE = 'agnes:workflow-ask'
export const FIRST_ASK_MAX_CHARS = 4000
export const WORKING_COPY_MAX_BYTES = 256 * 1024
export const PROPOSED_OPS_MAX = 500
export const WORKING_COPY_WAIT_MS = 3_000
const STEP_NAME = /^[a-z][a-z0-9_]{0,31}$/
const PAGE_TABS: ReadonlySet<string> = new Set([
  'diagram',
  'readiness',
  'runs',
  'approvals',
  'definition',
  'settings',
])
const RUN_ID = /^[A-Za-z0-9_-]{1,80}$/
export const PAGE_SUMMARY_MAX = 8000

type WorkingCopyPage = NonNullable<WorkingCopy['page']>

function pageFrom(raw: unknown): WorkingCopyPage | null {
  if (!isRecord(raw) || typeof raw.tab !== 'string' || !PAGE_TABS.has(raw.tab)) return null
  const page: WorkingCopyPage = { tab: raw.tab as WorkingCopyPage['tab'] }
  if (typeof raw.run_id === 'string' && RUN_ID.test(raw.run_id)) page.run_id = raw.run_id
  if (typeof raw.version === 'number' && Number.isInteger(raw.version) && raw.version > 0)
    page.version = raw.version
  if (
    typeof raw.summary === 'string' &&
    raw.summary.trim() &&
    raw.summary.length <= PAGE_SUMMARY_MAX
  )
    page.summary = raw.summary
  return page
}

export class WorkingCopyMissing extends Error {
  constructor() {
    super('The diagram’s unsaved changes could not be read, so nothing was sent.')
  }
}

export type StartOverState = 'ready' | 'empty' | 'busy'

const START_OVER_STATES: readonly unknown[] = ['ready', 'empty', 'busy']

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

export function proposeChatSrc(artifactId: string, question?: string | null): string {
  const params = new URLSearchParams({ embedded: '1', workflow: artifactId, [PROPOSE_PARAM]: '1' })
  if (question) params.set('q', question)
  return `/chat?${params.toString()}`
}

export function startOverStateOf(
  message: Record<string, unknown>,
  artifactId: string,
): StartOverState | null {
  if (message.type !== WORKFLOW_CONVERSATION_MESSAGE || message.artifactId !== artifactId)
    return null
  return START_OVER_STATES.includes(message.startOver)
    ? (message.startOver as StartOverState)
    : null
}

export function startOverAsked(data: unknown, artifactId: string): boolean {
  return (
    isRecord(data) && data.type === WORKFLOW_START_OVER_MESSAGE && data.artifactId === artifactId
  )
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
  const page = pageFrom(data.page)
  if (page) copy.page = page
  return copy
}

export interface DesignerAsk {
  id: string
  text: string
  send: boolean
}

const ASK_ID = /^[A-Za-z0-9_-]{1,80}$/

export function designerAskFrom(data: unknown, artifactId: string): DesignerAsk | null {
  if (!isRecord(data) || data.type !== WORKFLOW_ASK_MESSAGE) return null
  if (data.artifactId !== artifactId) return null
  const { id, text } = data
  if (typeof id !== 'string' || !ASK_ID.test(id)) return null
  if (typeof text !== 'string' || !text.trim() || text.length > FIRST_ASK_MAX_CHARS) return null
  return { id, text, send: data.send === true }
}

export function proposedOps(value: unknown): Record<string, unknown>[] | null {
  if (!Array.isArray(value) || value.length === 0 || value.length > PROPOSED_OPS_MAX) return null
  const ops: unknown[] = value
  return ops.every(isRecord) ? ops : null
}
