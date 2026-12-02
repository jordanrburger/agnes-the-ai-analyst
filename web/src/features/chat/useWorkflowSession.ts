import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { errorCode, type ChatApi } from './api'
import { chatLimitOf, chatLimitReached } from './errorCopy'
import type { TranscriptState } from './model'

export type DesignerClient = Pick<ChatApi, 'workflowSessions' | 'createWorkflowDesigner'>

interface Opened {
  chatId: string
  replacement: boolean
  title: string | null
}

export type WorkflowSession =
  | { status: 'resolving' }
  | ({ status: 'ready' } & Opened)
  | { status: 'refused'; message: string; retry: RefusalRetry }

export type RefusalRetry = 'limit' | 'failure' | null

export interface WorkflowDesigner {
  state: WorkflowSession
  replace: () => void
  retry: () => void
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

function refusalCode(error: unknown): string {
  if (!(error instanceof ApiError) || !isRecord(error.detail)) return ''
  const detail = error.detail.detail
  return isRecord(detail) && typeof detail.error === 'string' ? detail.error : ''
}

export function workflowRefusal(error: unknown): string {
  if (errorCode(error) === 'concurrency_cap')
    return `${chatLimitReached(chatLimitOf(error))} Wait for one to finish, then try again.`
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

function retryOf(error: unknown): RefusalRetry {
  if (errorCode(error) === 'concurrency_cap') return 'limit'
  const code = refusalCode(error)
  if (code === 'feature_disabled' || code === 'workflow_trashed') return null
  if (error instanceof ApiError && (error.status === 403 || error.status === 404)) return null
  return 'failure'
}

const refused = (error: unknown): WorkflowSession => ({
  status: 'refused',
  message: workflowRefusal(error),
  retry: retryOf(error),
})

export const cannotContinue = (state: Pick<TranscriptState, 'readOnly' | 'companionClosed'>) =>
  state.readOnly || state.companionClosed !== null

async function started(
  client: DesignerClient,
  workflow: string,
  replacement: boolean,
): Promise<Opened> {
  const made = await client.createWorkflowDesigner(workflow)
  return { chatId: made.id, replacement, title: null }
}

async function opened(client: DesignerClient, workflow: string): Promise<Opened> {
  const [current] = await client.workflowSessions(workflow)
  if (!current) return started(client, workflow, false)
  return { chatId: current.id, replacement: false, title: current.title ?? null }
}

export function useWorkflowSession(
  client: DesignerClient,
  workflow: string | undefined,
): WorkflowDesigner {
  const [state, setState] = useState<WorkflowSession>({ status: 'resolving' })
  const [resolvedFor, setResolvedFor] = useState(workflow)
  const [attempt, setAttempt] = useState(0)
  const live = useRef(state)
  live.current = state
  if (resolvedFor !== workflow) {
    setResolvedFor(workflow)
    setState({ status: 'resolving' })
  }

  useEffect(() => {
    if (!workflow) return
    let cancelled = false
    opened(client, workflow).then(
      (session) => {
        if (!cancelled) setState({ status: 'ready', ...session })
      },
      (error: unknown) => {
        if (!cancelled) setState(refused(error))
      },
    )
    return () => {
      cancelled = true
    }
  }, [client, workflow, attempt])

  const retry = useCallback(() => {
    setState({ status: 'resolving' })
    setAttempt((count) => count + 1)
  }, [])

  const replace = useCallback(() => {
    const current = live.current
    if (!workflow || current.status !== 'ready' || current.replacement) return
    setState({ status: 'resolving' })
    started(client, workflow, true).then(
      (session) => {
        if (live.current.status !== 'resolving') return
        setState({ status: 'ready', ...session })
      },
      (error: unknown) => {
        if (live.current.status === 'resolving') setState(refused(error))
      },
    )
  }, [client, workflow])

  return { state, replace, retry }
}
