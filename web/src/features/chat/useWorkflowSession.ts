import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import type { ChatApi } from './api'
import type { TranscriptState } from './model'
import { WORKFLOW_SESSIONS_MESSAGE, tellParent, type DesignerConversation } from './workflowPropose'

export type DesignerClient = Pick<ChatApi, 'workflowSessions' | 'createWorkflowDesigner'>

interface Opened {
  chatId: string
  earlier: string | null
  viewing: 'current' | 'earlier'
  replacement: boolean
}

export type WorkflowSession =
  | { status: 'resolving' }
  | ({ status: 'ready' } & Opened)
  | { status: 'refused'; message: string }

export interface WorkflowDesigner {
  state: WorkflowSession
  startOver: () => void
}

export const EARLIER_CONVERSATION_NOTE =
  'This is an earlier conversation with the designer. You can read it, but it cannot continue.'

const REPLACED_TOAST =
  'This designer conversation could no longer continue, so a new one was started. The old one is under Show earlier conversation.'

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

export const cannotContinue = (state: Pick<TranscriptState, 'readOnly' | 'companionClosed'>) =>
  state.readOnly || state.companionClosed !== null

async function started(
  client: DesignerClient,
  workflow: string,
  replacement: boolean,
): Promise<Opened> {
  const made = await client.createWorkflowDesigner(workflow)
  const rows = await client.workflowSessions(workflow).catch(() => [])
  const earlier = rows.find((row) => row.id !== made.id && (row.message_count ?? 0) > 0)
  return { chatId: made.id, earlier: earlier?.id ?? null, viewing: 'current', replacement }
}

async function opened(
  client: DesignerClient,
  workflow: string,
  conversation: DesignerConversation,
): Promise<Opened> {
  if (conversation === 'new') return started(client, workflow, false)
  const [current, earlier] = await client.workflowSessions(workflow)
  if (!current) return started(client, workflow, false)
  if (conversation === 'earlier' && earlier)
    return { chatId: earlier.id, earlier: earlier.id, viewing: 'earlier', replacement: false }
  return {
    chatId: current.id,
    earlier: earlier?.id ?? null,
    viewing: 'current',
    replacement: false,
  }
}

export function useWorkflowSession(
  client: DesignerClient,
  workflow: string | undefined,
  conversation: DesignerConversation = 'current',
): WorkflowDesigner {
  const [asked] = useState(conversation)
  const [state, setState] = useState<WorkflowSession>({ status: 'resolving' })
  const [resolvedFor, setResolvedFor] = useState(workflow)
  const live = useRef(state)
  live.current = state
  if (resolvedFor !== workflow) {
    setResolvedFor(workflow)
    setState({ status: 'resolving' })
  }

  useEffect(() => {
    if (!workflow) return
    let cancelled = false
    opened(client, workflow, asked).then(
      (session) => {
        if (!cancelled) setState({ status: 'ready', ...session })
      },
      (error: unknown) => {
        if (!cancelled) setState({ status: 'refused', message: workflowRefusal(error) })
      },
    )
    return () => {
      cancelled = true
    }
  }, [client, workflow, asked])

  const earlier = state.status === 'ready' ? state.earlier !== null : null
  const viewing = state.status === 'ready' ? state.viewing : null
  useEffect(() => {
    if (!workflow || earlier === null || viewing === null) return
    tellParent({ type: WORKFLOW_SESSIONS_MESSAGE, artifactId: workflow, earlier, viewing })
  }, [workflow, earlier, viewing])

  const startOver = useCallback(() => {
    const current = live.current
    if (!workflow || current.status !== 'ready') return
    if (current.viewing !== 'current' || current.replacement) return
    setState({ status: 'resolving' })
    started(client, workflow, true).then(
      (session) => {
        if (live.current.status !== 'resolving') return
        setState({ status: 'ready', ...session })
        toast.info(REPLACED_TOAST)
      },
      (error: unknown) => {
        if (live.current.status === 'resolving')
          setState({ status: 'refused', message: workflowRefusal(error) })
      },
    )
  }, [client, workflow])

  return { state, startOver }
}
