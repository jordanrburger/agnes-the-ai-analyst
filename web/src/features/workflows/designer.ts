import type { WorkflowShow } from './types'

export const DESIGNER_PARAM = 'designer'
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

export function designerChatSrc(artifactId: string): string {
  const params = new URLSearchParams({ embedded: '1', workflow: artifactId })
  return `/chat?${params.toString()}`
}

export function designerRequested(searchStr: string): boolean {
  return new URLSearchParams(searchStr).get(DESIGNER_PARAM) === '1'
}

export function withDesigner(pathname: string, searchStr: string, on: boolean): string {
  const params = new URLSearchParams(searchStr)
  if (on) params.set(DESIGNER_PARAM, '1')
  else params.delete(DESIGNER_PARAM)
  const rest = params.toString()
  return rest ? `${pathname}?${rest}` : pathname
}

export function isWorkflowSignal(message: Record<string, unknown>, artifactId: string): boolean {
  return (
    (message.type === WORKFLOW_SAVED_MESSAGE || message.type === WORKFLOW_TURN_END_MESSAGE) &&
    message.artifactId === artifactId
  )
}

export function headVersion(show: WorkflowShow): number | null {
  return show.version?.version_number ?? show.versions[0]?.version_number ?? null
}

export function versionLine(show: WorkflowShow): string {
  const head = headVersion(show)
  if (head === null) return 'No version saved yet'
  const active = show.active_version
  if (active === head) return `Version ${head} · active`
  if (active === null || active === undefined)
    return `Version ${head} (draft) · no version is active`
  return `Version ${head} (draft) · version ${active} is active`
}
