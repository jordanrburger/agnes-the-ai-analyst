import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import {
  bodyOf,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../../features/improvement/testing/harness'

stubFetch()

const PATH = '/api/memory/proposals/prop_1'

describe('/admin/improvement/proposals/$proposal_id', () => {
  it('approves an edited statement', async () => {
    renderAt('/admin/improvement/proposals/prop_1', {
      [`GET ${PATH}`]: () => json({ ...proposal(), evidence: [], verification: null }),
      'GET /api/memory/checks': () => json({ checks: [] }),
      [`PATCH ${PATH}`]: () =>
        json({
          proposal: { ...proposal({ status: 'applied' }), evidence: [], verification: null },
          item: null,
        }),
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Approve this proposal' }))
    const statement = dialog.getByLabelText('Statement')
    await user.clear(statement)
    await user.type(statement, 'Bench is the is_bench flag')
    await user.click(dialog.getByRole('button', { name: 'Approve and apply' }))
    await waitFor(async () =>
      expect(await bodyOf('PATCH', PATH)).toMatchObject({
        decision: 'approve',
        statement: 'Bench is the is_bench flag',
        domain_ids: ['md_finance'],
      }),
    )
  })

  it('links the conversation only when the server gave a link, and renders the quote as Markdown', async () => {
    const evidence = (id: string, conversation_url: string | null) => ({
      id,
      evidence_kind: 'signal',
      source: 'chat',
      thread_id: id,
      user_id: 'u1',
      user_name: 'Dana Novak',
      signal_kind: null,
      statement: 'Bench.',
      evidence_quote: 'It is **the flag** with `is_bench` ![x](https://evil.example/p.png)',
      conversation_end: null,
      legacy_item_id: null,
      conversation_url,
    })
    renderAt('/admin/improvement/proposals/prop_1', {
      [`GET ${PATH}`]: () =>
        json({
          ...proposal(),
          evidence: [evidence('c1', '/chat?session=c1'), evidence('c2', null)],
          verification: null,
        }),
      'GET /api/memory/checks': () => json({ checks: [] }),
    })
    const link = await screen.findByRole('link', { name: 'Open chat' })
    expect(link).toHaveAttribute('href', '/chat?session=c1')
    expect(screen.getAllByText('Chat')).toHaveLength(1)
    expect(screen.getAllByText('is_bench')).toHaveLength(2)
    expect(screen.getAllByText('the flag')).toHaveLength(2)
    expect(document.querySelector('img')).toBeNull()
  })
})
