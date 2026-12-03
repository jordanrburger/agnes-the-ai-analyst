import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ApprovalDecisionView } from './ApprovalDecisionView'
import type { ApprovalCard } from './model'

// What the server sends for an app write whose app declared its approval wording.
const PREVIEW = {
  kind: 'action',
  tool: 'data_app_action_call',
  headline: 'Accept 32 findings for Acme CZ in November 2026 with this reason?',
  destructive: false,
  readable: false,
  artifact_title: null,
  artifact_url: null,
  sentence: [
    { text: 'Accept 32 findings for Acme CZ in November 2026 with this reason?', strong: true },
  ],
  facts: [
    { label: 'Reason', value: 'Foreign or private partners, no Czech company ID exists' },
    { label: 'Accepted by', value: 'Jana Doe' },
  ],
  allow_label: 'Accept',
  warnings: [],
  refusals: [],
  notes: [
    "Recorded on the month's certification. A blocking finding can't be accepted; it has to be fixed.",
    'Runs in Finance as you.',
  ],
  body: null,
  body_format: null,
  body_truncated: false,
  body_total_chars: null,
  body_label: null,
  markdown_source: null,
  markdown_source_truncated: false,
  markdown_source_total_chars: null,
  queries: [],
  queries_omitted: 0,
}

const card: ApprovalCard = {
  kind: 'approval',
  requestId: 'r1',
  tool: 'mcp__agnes__data_app_action_call',
  command: JSON.stringify({ slug: 'finance', action: 'resolve-close-findings', parameters: {} }),
  plan: '',
  preview: PREVIEW as never,
  decision: null,
  sending: false,
}

describe('an app write in the app’s own words', () => {
  it('asks the app’s question, lists its facts and approves with its verb', async () => {
    const onDecide = vi.fn()
    render(<ApprovalDecisionView card={card} brand="Agnes" onDecide={onDecide} />)
    expect(
      screen.getByText('Accept 32 findings for Acme CZ in November 2026 with this reason?'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Foreign or private partners, no Czech company ID exists'),
    ).toBeInTheDocument()
    expect(screen.getByText(/Runs in Finance as you/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Allow' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(onDecide).toHaveBeenCalledWith('allow')
  })
})
