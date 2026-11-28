import { stepsOf } from './editor/ops'
import { stepLabel } from './present'
import type { Definition, WorkflowShow } from './types'

export const DESIGNER_PARAM = 'designer'
export const ASK_PARAM = 'ask'
export const WORKFLOW_SAVED_MESSAGE = 'agnes:workflow-saved'
export const WORKFLOW_TURN_END_MESSAGE = 'agnes:workflow-turn-end'
export const WORKFLOW_RENAMED_MESSAGE = 'agnes:workflow-renamed'

const firstAsks = new Map<string, string>()

export function handFirstAsk(artifactId: string, text: string): void {
  firstAsks.set(artifactId, text)
}

export function takeFirstAsk(artifactId: string): string | null {
  const text = firstAsks.get(artifactId) ?? null
  firstAsks.delete(artifactId)
  return text
}

export function canDesign(show: WorkflowShow | undefined, isAdmin = false): boolean {
  return (
    show !== undefined &&
    show.can_manage === true &&
    show.deputy_view !== true &&
    show.artifact_status !== 'trashed' &&
    (show.instance !== true || isAdmin)
  )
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

function href(pathname: string, params: URLSearchParams): string {
  const rest = params.toString()
  return rest ? `${pathname}?${rest}` : pathname
}

export function designerHref(pathname: string, searchStr: string): string {
  const params = new URLSearchParams(searchStr)
  params.delete('tab')
  params.delete(ASK_PARAM)
  params.set(DESIGNER_PARAM, '1')
  return href(pathname, params)
}

export function withoutDesigner(pathname: string, searchStr: string, toDiagram: boolean): string {
  const params = new URLSearchParams(searchStr)
  params.delete(DESIGNER_PARAM)
  params.delete(ASK_PARAM)
  if (toDiagram) params.delete('tab')
  return href(pathname, params)
}

export function savedVersionOf(
  message: Record<string, unknown>,
  artifactId: string,
): number | null {
  if (message.type !== WORKFLOW_SAVED_MESSAGE || message.artifactId !== artifactId) return null
  const version = message.version
  return typeof version === 'number' && Number.isInteger(version) && version > 0 ? version : null
}

export function headVersion(show: WorkflowShow): number | null {
  return show.version?.version_number ?? show.versions[0]?.version_number ?? null
}
