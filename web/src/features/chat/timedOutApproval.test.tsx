import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { HistoryMessage, ToolPart } from './model'
import { runFooter, runLabel } from './steps'
import { TimedOutApprovalCard } from './TimedOutApprovalCard'
import { historyToMessage } from './transcriptReducer'
import { timedOutFromHistory } from './timedOutApproval'

const tool = 'mcp__agnes-foundation__create_agent_from_conversation'

const reloaded = (approvalAction?: string) => {
  const row: HistoryMessage = {
    id: 'a1',
    role: 'assistant',
    content: '',
    parts: [
      {
        type: 'tool',
        tool,
        tool_use_id: 'tu-1',
        state: 'output-error',
        is_error: true,
        args: { name: 'Access Auditor' },
        result: 'Waited for your OK; not done.',
        approval: 'timeout',
        ...(approvalAction ? { approval_action: approvalAction } : {}),
      },
    ],
  }
  const message = historyToMessage(row)
  if (!message) throw new Error('no message')
  return message
}

describe('timed-out approval card', () => {
  it('comes back after a reload with what was not done', () => {
    const message = reloaded('Create the agent “Access Auditor”')
    expect(timedOutFromHistory(message.parts, {}, 'Agnes')).toEqual([
      { key: 'timed-out-tu-1', title: 'Create the agent “Access Auditor”' },
    ])
    const [fallback] = timedOutFromHistory(reloaded().parts, {}, 'Agnes')
    expect(fallback?.title).toMatch(/^Allow Agnes to use /)
  })

  it('is not drawn twice while the live card for the same call is shown', () => {
    const message = reloaded('Create the agent “Access Auditor”')
    const parts = [...message.parts, { type: 'decision' as const, requestId: 'appr-1' }]
    const decisions = {
      'appr-1': {
        kind: 'approval' as const,
        requestId: 'appr-1',
        tool,
        command: '',
        plan: '',
        preview: undefined,
        toolUseId: 'tu-1',
        decision: 'timeout' as const,
        sending: false,
      },
    }
    expect(timedOutFromHistory(parts, decisions, 'Agnes')).toEqual([])
  })

  it('asks the agent to request the action again, and never runs it itself', () => {
    const onSend = vi.fn()
    render(<TimedOutApprovalCard title="Create the agent “Access Auditor”" onSend={onSend} />)
    fireEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(onSend).toHaveBeenCalledWith(
      'Please try again now: create the agent “Access Auditor”. The earlier request timed out before I could answer, so show me a new approval card.',
    )
  })

  it('shows the step as not done, not as a failed command', () => {
    const [part] = reloaded().parts
    if (part?.type !== 'tool') throw new Error('no tool part')
    const steps: ToolPart[] = [part]
    expect(runLabel(steps, false, 0, false)).toBe('Waited for your OK; not done')
    expect(runFooter(steps, false, false)).toBeNull()
  })
})
