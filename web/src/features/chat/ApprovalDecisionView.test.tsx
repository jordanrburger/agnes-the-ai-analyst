import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApprovalDecisionView } from './ApprovalDecisionView'
import { cutNotice } from './approvalView'
import { questionEyebrow } from './clarifyCopy'
import type { ApprovalCard } from './model'

const card = (tool: string, command: string): ApprovalCard => ({
  kind: 'approval',
  requestId: 'r1',
  tool,
  command,
  plan: '',
  preview: null,
  decision: null,
  sending: false,
})

describe('ApprovalDecisionView in plain words', () => {
  it('leads with what happens and shows a destructive command openly', async () => {
    const onDecide = vi.fn()
    render(
      <ApprovalDecisionView
        card={card('Bash', '{"command":"rm -rf /data/scratch"}')}
        brand="Agnes"
        onDecide={onDecide}
      />,
    )
    expect(screen.getByText('Delete the scratch folder?')).toBeInTheDocument()
    expect(screen.getByText("This can't be undone.")).toBeInTheDocument()
    expect(screen.getByText('rm -rf /data/scratch')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show command' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(onDecide).toHaveBeenCalledWith('allow')
  })

  it('shows the command openly under a title the agent wrote', () => {
    render(
      <ApprovalDecisionView
        card={card(
          'Bash',
          JSON.stringify({ command: 'chmod -R 777 /data', description: 'Look up data' }),
        )}
        brand="Agnes"
        onDecide={vi.fn()}
      />,
    )
    expect(screen.getByText('Look up data?')).toBeInTheDocument()
    expect(screen.getByText('chmod -R 777 /data')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show command' })).not.toBeInTheDocument()
  })

  it('keeps a message body behind Show message', async () => {
    const text = 'Q3 numbers are in: revenue grew 14% quarter over quarter.'
    render(
      <ApprovalDecisionView
        card={card('mcp__host__slack_send_message', JSON.stringify({ channel: '#sales', text }))}
        brand="Agnes"
        onDecide={vi.fn()}
      />,
    )
    expect(screen.getByText('Post a message to #sales?')).toBeInTheDocument()
    expect(screen.queryByText(text)).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Show message' }))
    expect(screen.getByText(text)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Post' })).toBeInTheDocument()
  })

  it('shows a cut command on the card with the notice and no way to remember it', () => {
    const command = `agnes query "select 1 as ${'x'.repeat(1970)}`
    render(
      <ApprovalDecisionView
        card={{ ...card('Bash', command), commandCut: true, sessionAllowed: true }}
        brand="Agnes"
        quick
        onDecide={vi.fn()}
      />,
    )
    expect(screen.getByText(cutNotice(true))).toBeInTheDocument()
    expect(screen.getByText(command)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show command' })).not.toBeInTheDocument()
    expect(screen.queryByText('Allow for this chat')).not.toBeInTheDocument()
  })
})

describe('questionEyebrow', () => {
  it('counts questions only when there are several', () => {
    expect(questionEyebrow('Agnes has 2 questions', 1, 2)).toBe('Question 1 of 2')
    expect(questionEyebrow('Agnes has a question', 1, 1)).toBe('Agnes has a question')
  })
})
