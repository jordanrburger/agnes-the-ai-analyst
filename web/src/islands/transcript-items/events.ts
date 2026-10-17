export const NOTICE = 'agnes:transcript-notice'
export const NOTICE_ACTION = 'agnes:transcript-notice-action'
export const NOTICE_RETIRE = 'agnes:transcript-notice-retire'
export const ARTIFACT = 'agnes:transcript-artifact'
export const CLEAR = 'agnes:transcript-clear'

export type Tone = 'info' | 'warn' | 'error'

export type NoticeDetail = {
  id: string
  slot: HTMLElement
  text: string
  tone: Tone
  detail?: string
  actionLabel?: string
}

export type ArtifactItem = {
  id: string
  version: number
  url: string
  title: string
  created: boolean
  visibility?: string
  audience?: string
}

export type ArtifactDetail = {
  id: string
  slot: HTMLElement
  artifact: ArtifactItem
  undoable: boolean
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

export function asNotice(detail: unknown): NoticeDetail | null {
  const d = record(detail)
  if (!d || typeof d.id !== 'string' || !(d.slot instanceof HTMLElement) || !text(d.text))
    return null
  const tone: Tone = d.tone === 'error' ? 'error' : d.tone === 'info' ? 'info' : 'warn'
  return {
    id: d.id,
    slot: d.slot,
    text: d.text as string,
    tone,
    detail: text(d.detail),
    actionLabel: text(d.actionLabel),
  }
}

const READER_URL = /^https?:\/\/[^/]+\/p\/[A-Za-z0-9_-]+$/

function readerOrigin(): string {
  return document.body?.dataset.artifactReaderOrigin ?? ''
}

function isReaderUrl(url: string): boolean {
  if (!READER_URL.test(url)) return false
  if (url.startsWith('https://')) return true
  const origin = readerOrigin()
  try {
    return origin !== '' && new URL(url).origin === origin
  } catch {
    return false
  }
}

export function asArtifact(detail: unknown): ArtifactDetail | null {
  const d = record(detail)
  const a = record(d?.artifact)
  if (!d || !a || typeof d.id !== 'string' || !(d.slot instanceof HTMLElement)) return null
  const url = typeof a.url === 'string' ? a.url.replace(/\/+$/, '') : ''
  if (!isReaderUrl(url) || !text(a.id) || !Number.isInteger(a.version) || (a.version as number) < 1)
    return null
  return {
    id: d.id,
    slot: d.slot,
    undoable: d.undoable === true,
    artifact: {
      id: a.id as string,
      version: a.version as number,
      url,
      title: text(a.title) ?? 'Untitled artifact',
      created: a.created === true,
      visibility: text(a.visibility),
      audience: text(a.audience),
    },
  }
}

export function idOf(detail: unknown): string | null {
  const d = record(detail)
  return d && typeof d.id === 'string' ? d.id : null
}

export const RUN = 'agnes:transcript-run'
export const STEP = 'agnes:transcript-step'
export const RUN_UPDATE = 'agnes:transcript-run-update'
export const RUNS_SETTLE = 'agnes:transcript-runs-settle'

export type StepState = 'running' | 'done' | 'error' | 'unknown' | 'stopped'

export type Step = {
  stepId: string
  tool: string
  present: string
  past: string
  state: StepState
  startedAt?: number
  elapsedMs?: number
  approval?: string
  href?: string
  errorText?: string
  connect?: { label: string; href: string }
  resultNode?: Node | null
  inputNodes?: Node[]
}

export type RunDetail = { id: string; slot: HTMLElement; live: boolean }

const STEP_STATES: readonly StepState[] = ['running', 'done', 'error', 'unknown', 'stopped']

export function asRun(detail: unknown): RunDetail | null {
  const d = record(detail)
  if (!d || typeof d.id !== 'string' || !(d.slot instanceof HTMLElement)) return null
  return { id: d.id, slot: d.slot, live: d.live === true }
}

export function asStepPatch(
  detail: unknown,
): ({ runId: string; stepId: string } & Partial<Step>) | null {
  const d = record(detail)
  if (!d || typeof d.runId !== 'string' || typeof d.stepId !== 'string') return null
  const patch: { runId: string; stepId: string } & Partial<Step> = {
    runId: d.runId,
    stepId: d.stepId,
  }
  if (typeof d.tool === 'string') patch.tool = d.tool
  if (text(d.present)) patch.present = d.present as string
  if (text(d.past)) patch.past = d.past as string
  const state = STEP_STATES.find((s) => s === d.state)
  if (state) patch.state = state
  if (typeof d.startedAt === 'number') patch.startedAt = d.startedAt
  if (typeof d.elapsedMs === 'number') patch.elapsedMs = d.elapsedMs
  if (text(d.approval)) patch.approval = d.approval as string
  if (typeof d.href === 'string' && d.href.startsWith('/') && !d.href.startsWith('//'))
    patch.href = d.href
  if (text(d.errorText)) patch.errorText = d.errorText as string
  const c = record(d.connect)
  if (c && text(c.label) && typeof c.href === 'string' && c.href.startsWith('/')) {
    patch.connect = { label: c.label as string, href: c.href }
  }
  if (d.resultNode instanceof Node) patch.resultNode = d.resultNode
  if (Array.isArray(d.inputNodes))
    patch.inputNodes = d.inputNodes.filter((n): n is Node => n instanceof Node)
  return patch
}

export function asRunUpdate(detail: unknown): { id: string; recovered: boolean } | null {
  const d = record(detail)
  if (!d || typeof d.id !== 'string') return null
  return { id: d.id, recovered: d.recovered === true }
}
