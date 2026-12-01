import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { AgentIndexRow } from './model'
import { AgnesRow } from './AgnesRow'
import { SimpleAgentRow, type TopicToggle } from './SimpleAgentRow'
import { InRouter } from '../../test-router'

const AGENT = {
  id: 'a1',
  name: 'Chief of Staff',
  slug: 'chief-of-staff',
  status: 'ready',
  mine: true,
  is_default: false,
  ownership: { kind: 'mine' },
} as unknown as AgentIndexRow

function mount(topicToggle?: TopicToggle, compact = false) {
  render(
    <InRouter>
      <SimpleAgentRow
        agent={AGENT}
        brand="Agnes"
        open={false}
        state={{ unread: false, needsYou: null, preview: null }}
        renaming={false}
        menu={[{ label: 'Rename', onSelect: vi.fn() }]}
        onOpen={vi.fn()}
        onRename={vi.fn()}
        onRenameDone={vi.fn()}
        topicToggle={topicToggle}
        compact={compact}
      />
    </InRouter>,
  )
}

describe('SimpleAgentRow topic arrow', () => {
  it('expands and collapses the agent topics with an arrow beside the row menu', async () => {
    const onToggle = vi.fn()
    mount({ expanded: false, count: 2, onToggle })
    const arrow = screen.getByRole('button', { name: 'Show 2 topics of Chief of Staff' })
    expect(arrow).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(arrow)
    expect(onToggle).toHaveBeenCalledOnce()
  })

  it('names the arrow for hiding while the topics show', () => {
    mount({ expanded: true, count: 1, onToggle: vi.fn() })
    expect(screen.getByRole('button', { name: 'Hide topics of Chief of Staff' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })

  it('draws no arrow for an agent without open topics', () => {
    mount(undefined)
    expect(screen.queryByRole('button', { name: /topics of/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'More for Chief of Staff' })).toBeInTheDocument()
  })
})


describe('AgnesRow topic arrow', () => {
  it('gives the default agent the same arrow for its topics', async () => {
    const onToggle = vi.fn()
    render(
      <InRouter>
        <AgnesRow
          agent={{ ...AGENT, is_default: true } as AgentIndexRow}
          brand="Agnes"
          open={false}
          unread={false}
          menu={[]}
          onOpen={vi.fn()}
          topicToggle={{ expanded: false, count: 3, onToggle }}
        />
      </InRouter>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Show 3 topics of Agnes' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })
})
