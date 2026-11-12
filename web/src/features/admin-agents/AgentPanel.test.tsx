import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { ReachGroups } from './AgentPanel'
import type { AdminAgentRow } from './types'

const ROW = {
  id: 'a1',
  name: 'Revenue helper',
  owner_name: 'Dana Novak',
  owner_state: 'active',
  reach: {
    kind: 'narrowed',
    knowledge: 0,
    plugins: 1,
    connections: 1,
    tables_mode: 'selected',
    plugins_mode: 'selected',
    connections_mode: 'selected',
    memory_mode: 'selected',
    items: [{ type: 'connection', name: 'Keboola', acts_as_owner: true }],
  },
} as unknown as AdminAgentRow

describe('ReachGroups', () => {
  it('says the acts-as sentence once, with a short label on the chip', () => {
    const { container } = render(<ReachGroups row={ROW} />)
    const sentence =
      'Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account.'
    expect(screen.getByText(sentence)).toBeInTheDocument()
    expect(container.textContent?.split(sentence).length).toBe(2)
    expect(container.textContent).toContain(', uses Dana’s account')
  })
})
