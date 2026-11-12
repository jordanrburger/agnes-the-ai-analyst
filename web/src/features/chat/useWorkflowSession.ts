import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import type { ChatApi } from './api'

export type WorkflowSession =
  | { status: 'resolving' }
  | { status: 'ready'; chatId: string }
  | { status: 'refused'; message: string }

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

function refusalCode(error: unknown): string {
  if (!(error instanceof ApiError) || !isRecord(error.detail)) return ''
  const detail = error.detail.detail
  return isRecord(detail) && typeof detail.error === 'string' ? detail.error : ''
}

export function workflowRefusal(error: unknown): string {
  const code = refusalCode(error)
  if (code === 'feature_disabled') return 'Workflows are turned off on this instance.'
  if (code === 'workflow_trashed') return 'This workflow is in the trash.'
  if (error instanceof ApiError && error.status === 403) {
    return 'Only people who can edit this workflow can use the designer.'
  }
  if (error instanceof ApiError && error.status === 404) {
    return 'This workflow does not exist or is not shared with you.'
  }
  return 'The designer chat could not be opened. Try again in a moment.'
}

export function useWorkflowSession(client: ChatApi, workflow: string | undefined): WorkflowSession {
  const [state, setState] = useState<WorkflowSession>({ status: 'resolving' })
  const [resolvedFor, setResolvedFor] = useState(workflow)
  if (resolvedFor !== workflow) {
    setResolvedFor(workflow)
    setState({ status: 'resolving' })
  }

  useEffect(() => {
    if (!workflow) return
    let cancelled = false
    const resolve = async () => {
      const rows = await client.workflowSessions(workflow)
      const mine = rows[0]
      return mine ? mine.id : (await client.createWorkflowDesigner(workflow)).id
    }
    resolve().then(
      (chatId) => {
        if (!cancelled) setState({ status: 'ready', chatId })
      },
      (error: unknown) => {
        if (!cancelled) setState({ status: 'refused', message: workflowRefusal(error) })
      },
    )
    return () => {
      cancelled = true
    }
  }, [client, workflow])

  return state
}
