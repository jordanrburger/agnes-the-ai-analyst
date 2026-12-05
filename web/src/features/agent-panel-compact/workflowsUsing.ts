import type { QueryClient } from '@tanstack/react-query'
import type { NoteAction } from '../../patterns'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { agentWorkflowsUsingKey, fetchAgentDetail } from '../agents-list/agentQueries'
import { workflowPage } from '../workflows/paths'
import type { CompactPanelApi } from './api'

export interface WorkflowUsing {
  artifact_id: string
  title: string | null
  version: number
  steps: string[]
  stopped: boolean
}

export interface WorkflowsUsing {
  data: WorkflowUsing[]
  hidden_count: number
}

export interface WorkflowsUsingNote {
  id: string
  tone: 'warn' | 'neutral'
  heading: string
  body: string
  actions: NoteAction[]
}

export const workflowsUsingKey = agentWorkflowsUsingKey

export async function fetchWorkflowsUsing(
  api: CompactPanelApi,
  queryClient: QueryClient,
  agentId: string,
): Promise<WorkflowsUsing | null> {
  const row: unknown = await fetchAgentDetail(queryClient, api.client, agentId)
  const raw: unknown = row && typeof row === 'object' ? Reflect.get(row, 'workflows_using') : null
  if (!raw || typeof raw !== 'object') return null
  const data = Reflect.get(raw, 'data')
  const hidden = Reflect.get(raw, 'hidden_count')
  return {
    data: Array.isArray(data) ? (data as WorkflowUsing[]) : [],
    hidden_count: typeof hidden === 'number' ? hidden : 0,
  }
}

const nameOf = (item: WorkflowUsing) => item.title?.trim() || 'Untitled workflow'

const open = (item: WorkflowUsing): NoteAction => ({
  label: `Open ${nameOf(item)}`,
  href: workflowPage(item.artifact_id),
})

export function workflowsUsingNotes(using: WorkflowsUsing): WorkflowsUsingNote[] {
  const stopped = using.data.filter((item) => item.stopped)
  const running = using.data.filter((item) => !item.stopped)
  const hidden = using.hidden_count
  const notes: WorkflowsUsingNote[] = []
  if (stopped.length > 0)
    notes.push({
      id: 'stopped',
      tone: 'warn',
      heading: `${pluralize(stopped.length, 'workflow')} stopped by an edit`,
      body: `${stopped.map(nameOf).join(', ')} ${pluralWord(stopped.length, 'was', 'were')} activated before this agent was edited. ${pluralWord(stopped.length, 'It stays', 'They stay')} stopped until activated again or the agent is put back.`,
      actions: stopped.map(open),
    })
  const total = running.length + hidden
  if (total > 0) {
    const names = running.map(nameOf)
    const parts = [
      ...(names.length > 0 ? [names.join(', ')] : []),
      ...(hidden > 0
        ? [pluralize(hidden, 'other workflow you cannot open', 'other workflows you cannot open')]
        : []),
    ]
    notes.push({
      id: 'in-use',
      tone: 'neutral',
      heading: `Used by ${pluralize(total, 'active workflow')}`,
      body: `${parts.join(' and ')} ${pluralWord(total, 'uses', 'use')} this agent. Changing this agent’s instructions, model, tone, knowledge, plugins or connections stops ${pluralWord(total, 'it', 'them')} until activated again.`,
      actions: running.map(open),
    })
  }
  return notes
}
