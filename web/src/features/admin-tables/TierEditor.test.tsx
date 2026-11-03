import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { TierEditor, type TierEditorProps } from './TierEditor'

const TIERS = [
  { groups: ['Finance'], reveal: 'show' },
  { groups: ['Support'], reveal: 'last4' },
]

function mount(overrides: Partial<TierEditorProps> = {}) {
  const onChange = vi.fn()
  render(
    <TierEditor
      column="ssn"
      info={{ name: 'ssn', type: 'VARCHAR', pii: true, samples: [], distinct: null }}
      remote={false}
      tiers={TIERS}
      groups={['Finance', 'Support', 'HR']}
      groupsLoading={false}
      groupsFailed={false}
      lockedReason={undefined}
      onChange={onChange}
      {...overrides}
    />,
  )
  return onChange
}

describe('TierEditor', () => {
  it('shows each tier as a group picker and a reveal, in order', () => {
    mount()
    expect(screen.getByRole('heading', { name: 'Tiers for ssn' })).toBeInTheDocument()
    expect(screen.getByText('Finance')).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Reveal for tier 1 of ssn' })).toHaveValue(
      'Show (verbatim)',
    )
    expect(screen.getByRole('combobox', { name: 'Reveal for tier 2 of ssn' })).toHaveValue('Last 4')
  })

  it('moves, removes and adds tiers', async () => {
    const user = userEvent.setup()
    const onChange = mount()
    await user.click(screen.getByRole('button', { name: 'Move tier 2 of ssn up' }))
    expect(onChange).toHaveBeenLastCalledWith([TIERS[1], TIERS[0]])
    await user.click(screen.getByRole('button', { name: 'Remove tier 1 of ssn' }))
    expect(onChange).toHaveBeenLastCalledWith([TIERS[1]])
    await user.click(screen.getByRole('button', { name: 'Add tier' }))
    expect(onChange).toHaveBeenLastCalledWith([...TIERS, { groups: [], reveal: 'show' }])
  })

  it('picks a group for a tier from the instance groups', async () => {
    const user = userEvent.setup()
    const onChange = mount()
    await user.click(screen.getByRole('combobox', { name: 'Groups for tier 2 of ssn' }))
    await user.click(await screen.findByRole('option', { name: 'HR' }))
    expect(onChange).toHaveBeenLastCalledWith([
      TIERS[0],
      { groups: ['Support', 'HR'], reveal: 'last4' },
    ])
  })

  it('says the groups could not be read and that a name can still be typed', () => {
    mount({ groups: [], groupsFailed: true })
    expect(screen.getByText(/Couldn't load this instance's groups/)).toBeInTheDocument()
  })

  it('says what is missing when a tier has no group', () => {
    mount({ tiers: [{ groups: [], reveal: 'show' }] })
    expect(screen.getByText(/Every tier needs at least one group/)).toBeInTheDocument()
  })
})
