import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { KindSummary } from './KindSummary'
import { NOW, Providers, notification } from './testSupport'

function renderSummary(overrides: Parameters<typeof notification>[0], unavailable = false) {
  const onOpenPage = vi.fn()
  render(
    <Providers>
      <KindSummary
        item={notification(overrides)}
        now={NOW}
        onOpenPage={onOpenPage}
        onMarkRead={vi.fn()}
        unavailable={unavailable}
      />
    </Providers>,
  )
  return onOpenPage
}

describe('KindSummary', () => {
  it('says what happened, to what, by whom and when, with a quiet reason', () => {
    renderSummary({
      kind: 'artifact_access_request_declined',
      title: 'Q3 revenue plan',
      body: 'Access declined · Jana Nováková',
      url: null,
      reason: 'You asked for access to an artifact',
    })
    expect(screen.getByRole('heading', { name: 'Access declined' })).toBeInTheDocument()
    expect(screen.getByText('Q3 revenue plan')).toBeInTheDocument()
    expect(screen.getByText(/Jana Nováková/)).toBeInTheDocument()
    expect(screen.getByText('You asked for access to an artifact')).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.queryByText(/no page to open/i)).toBeNull()
    expect(screen.queryByText(/Nothing to do/i)).toBeNull()
  })

  it('offers the one next step for the kind and opens it in the app', async () => {
    const onOpenPage = renderSummary({
      kind: 'agent_share_decision',
      title: 'Sales helper',
      body: 'Shared with Everyone',
      url: '/agents?open=ag_1',
      target_type: 'agent',
      target_id: 'ag_1',
    })
    await userEvent.click(screen.getByRole('link', { name: 'Open agent' }))
    expect(onOpenPage).toHaveBeenCalledWith(expect.anything(), '/agents?open=ag_1')
  })

  it('shows how handled work ended', () => {
    renderSummary({
      kind: 'artifact_expiry',
      title: 'Q3 revenue plan',
      body: 'Expires in 3 days',
      url: '/artifacts/art_7',
      resolved_at: '2026-10-08T10:00:00Z',
      resolution: 'Expiry date changed',
    })
    expect(screen.getByText('Handled: Expiry date changed')).toBeInTheDocument()
  })

  it('says the page is gone and offers no action when it is unavailable', () => {
    renderSummary(
      { kind: 'agent_share_decision', title: 'Sales helper', url: '/agents?open=ag_1' },
      true,
    )
    expect(
      screen.getByText(
        'You can’t open this page any more. You may have lost access, or it was deleted.',
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })
})
