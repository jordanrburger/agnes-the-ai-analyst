export const SERVICE_WORKFLOWS_PAGE = '/admin/service-workflows'

export function workflowPage(id: string, instance?: boolean | null): string {
  return `${instance ? SERVICE_WORKFLOWS_PAGE : '/workflows'}/${encodeURIComponent(id)}`
}

export function workflowRunHref(id: string, runId: string, instance?: boolean | null): string {
  return `${workflowPage(id, instance)}?tab=runs&run=${encodeURIComponent(runId)}`
}

export function workflowRunsHref(id: string, instance?: boolean | null): string {
  return `${workflowPage(id, instance)}?tab=runs&all=1`
}

export function workflowVersionsHref(id: string, instance?: boolean | null): string {
  return `${workflowPage(id, instance)}?tab=definition`
}
