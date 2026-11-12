import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { AgentIndexRow } from './model'
import { UnavailableAgentPane } from './UnavailableAgentPane'

const LEFT = {
  id: 'a9',
  name: 'Board metrics pack',
  slug: 'board-metrics-pack',
  status: 'ready',
  mine: false,
  is_default: false,
  ownership: {
    kind: 'shared',
    owner_name: 'Olga Petrova',
    owner_active: false,
    via_groups: [],
    via_everyone: true,
  },
} as unknown as AgentIndexRow

describe('UnavailableAgentPane', () => {
  it('keeps the hand-over advice and offers the recipient their own copy', async () => {
    const onDuplicate = vi.fn()
    render(
      <UnavailableAgentPane
        agent={LEFT}
        brand="Agnes"
        isAdmin={false}
        fullScreen={false}
        onClose={() => undefined}
        onDuplicate={onDuplicate}
      />,
    )
    expect(screen.getByText(/Ask an admin to hand it over\./)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Duplicate' }))
    expect(onDuplicate).toHaveBeenCalledTimes(1)
  })

  it('offers no copy when there is nothing to copy with', () => {
    render(
      <UnavailableAgentPane
        agent={LEFT}
        brand="Agnes"
        isAdmin={false}
        fullScreen={false}
        onClose={() => undefined}
      />,
    )
    expect(screen.queryByRole('button', { name: 'Duplicate' })).toBeNull()
  })
})
