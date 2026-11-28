import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { BindingsSection, bindingUses, removeReason, type BindingTools } from './BindingsSection'

const DEFINITION = {
  workflow: 'support-watch',
  goal: 'Tell finance',
  trigger: { form: { fields: { note: 'string' }, by: ['$bindings.boss'] } },
  bindings: {
    writer: { agent: 'default' },
    boss: { person: 'boss@example.com' },
    limit: { email: 'limits@example.com' },
    spare: { email: 'spare@example.com' },
  },
  do: [
    { draft: { agent: '$bindings.writer', task: 'Draft it for $bindings.boss' } },
    {
      decide: {
        switch: [
          {
            when: '$bindings.limit == $draft.output.to',
            do: [{ again: { agent: '$bindings.writer', task: 'Redo it' } }],
          },
          { default: 'end' },
        ],
      },
    },
  ],
}

function tools(): BindingTools {
  return {
    kinds: ['agent', 'person', 'email'],
    create: vi.fn(),
    put: vi.fn(),
    change: vi.fn(),
    add: vi.fn(),
    remove: vi.fn(),
  }
}

describe('bindingUses', () => {
  it('counts the steps that refer to each binding, a decision only for its own conditions', () => {
    const uses = bindingUses(DEFINITION)
    expect(uses.get('writer')).toEqual({ steps: ['draft', 'again'], elsewhere: false })
    expect(uses.get('limit')).toEqual({ steps: ['decide'], elsewhere: false })
    expect(uses.get('boss')).toEqual({ steps: ['draft'], elsewhere: true })
    expect(uses.get('spare')).toBeUndefined()
    expect(removeReason(uses.get('writer'))).toBe(
      '2 steps use it. Pick another binding there first.',
    )
    expect(removeReason(undefined)).toBeUndefined()
  })
})

describe('BindingsSection', () => {
  it('shows each binding with its kind, value and use, and removes only an unused one', async () => {
    const kit = tools()
    render(<BindingsSection definition={DEFINITION} tools={kit} placed={[]} />)
    expect(screen.getByText('Agent: default')).toBeInTheDocument()
    expect(screen.getByText('Used by 2 steps')).toBeInTheDocument()
    expect(screen.getByText('Not used yet')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'More for the binding Writer' }))
    const blocked = await screen.findByRole('menuitem', { name: /Remove/ })
    expect(blocked).toHaveAttribute('aria-disabled', 'true')
    expect(blocked).toHaveTextContent('2 steps use it. Pick another binding there first.')
    await userEvent.click(blocked)
    expect(kit.remove).not.toHaveBeenCalled()
    await userEvent.keyboard('{Escape}')

    await userEvent.click(screen.getByRole('button', { name: 'More for the binding Spare' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Remove' }))
    expect(kit.remove).toHaveBeenCalledWith('spare')
  })
})
