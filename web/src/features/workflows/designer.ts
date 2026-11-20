import { stepsOf } from './editor/ops'
import { stepLabel } from './present'
import type { Definition, WorkflowShow } from './types'

export const DESIGNER_PARAM = 'designer'
export const ASK_PARAM = 'ask'
export const WORKFLOW_SAVED_MESSAGE = 'agnes:workflow-saved'
export const WORKFLOW_TURN_END_MESSAGE = 'agnes:workflow-turn-end'
export const DESIGNER_POLL_MS = 10_000

export function canDesign(show: WorkflowShow | undefined): boolean {
  return (
    show !== undefined &&
    show.can_manage === true &&
    show.deputy_view !== true &&
    show.artifact_status !== 'trashed'
  )
}

export function designerChatSrc(artifactId: string, question?: string | null): string {
  const params = new URLSearchParams({ embedded: '1', workflow: artifactId })
  if (question) params.set('q', question)
  return `/chat?${params.toString()}`
}

export function stepAsk(name: string, title: string): string {
  return `Change the step “${title}” (\`${name}\`): `
}

export function askAbout(show: WorkflowShow, name: string): string | null {
  const body = stepsOf(show.version?.definition as Definition | undefined).get(name)
  return body ? stepAsk(name, stepLabel(name, body)) : null
}

export function askedStep(searchStr: string): string | null {
  return new URLSearchParams(searchStr).get(ASK_PARAM) || null
}

export function designerRequested(searchStr: string): boolean {
  return new URLSearchParams(searchStr).get(DESIGNER_PARAM) === '1'
}

export function withDesigner(pathname: string, searchStr: string, on: boolean): string {
  const params = new URLSearchParams(searchStr)
  if (on) params.set(DESIGNER_PARAM, '1')
  else {
    params.delete(DESIGNER_PARAM)
    params.delete(ASK_PARAM)
  }
  const rest = params.toString()
  return rest ? `${pathname}?${rest}` : pathname
}

export function withDesignerAsk(pathname: string, searchStr: string, step: string): string {
  const params = new URLSearchParams(searchStr)
  params.set(DESIGNER_PARAM, '1')
  params.set(ASK_PARAM, step)
  return `${pathname}?${params.toString()}`
}

export function withoutAsk(pathname: string, searchStr: string): string {
  const params = new URLSearchParams(searchStr)
  params.delete(ASK_PARAM)
  const rest = params.toString()
  return rest ? `${pathname}?${rest}` : pathname
}

export function isWorkflowSignal(message: Record<string, unknown>, artifactId: string): boolean {
  return (
    (message.type === WORKFLOW_SAVED_MESSAGE || message.type === WORKFLOW_TURN_END_MESSAGE) &&
    message.artifactId === artifactId
  )
}

export function savedVersionOf(
  message: Record<string, unknown>,
  artifactId: string,
): number | null {
  if (message.type !== WORKFLOW_SAVED_MESSAGE || message.artifactId !== artifactId) return null
  const version = message.version
  return typeof version === 'number' && Number.isInteger(version) && version > 0 ? version : null
}

export interface SavedBar {
  target: number
  newer: boolean
}

export function savedBarFor(saved: number | null, head: number | null): SavedBar | null {
  if (saved === null) return null
  if (head !== null && head > saved) return { target: head, newer: true }
  return { target: saved, newer: false }
}

export function headVersion(show: WorkflowShow): number | null {
  return show.version?.version_number ?? show.versions[0]?.version_number ?? null
}

export function versionLine(show: WorkflowShow): string {
  const head = headVersion(show)
  if (head === null) return 'No version saved yet'
  const active = show.active_version
  if (active === head) return `Version ${head} · active`
  if (active === null || active === undefined) return `Version ${head}, not active`
  return `Version ${head}, not active · version ${active} is active`
}
