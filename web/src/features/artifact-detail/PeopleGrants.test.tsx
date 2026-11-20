import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { PeopleEditor } from '../share-dialog/ShareDialog'
import { PeopleRows } from './PeopleGrants'

const ANA = { id: 'u1', email: 'ana@x.io', name: 'Ana', level: 'read' }

function editor(): PeopleEditor {
  return {
    people: [ANA],
    add: vi.fn(),
    setLevel: vi.fn(),
    setEnds: vi.fn(),
    remove: vi.fn(),
    registerSave: vi.fn(),
    dirty: false,
  }
}

describe('PeopleRows ownership', () => {
  it('starts the ownership offer from the role menu without changing the role', async () => {
    const people = editor()
    const onMakeOwner = vi.fn()
    render(
      <PeopleRows
        editor={people}
        dating={null}
        onDating={vi.fn()}
        isNew={() => false}
        ownership={{ offeredTo: null, onMakeOwner }}
      />,
    )
    await userEvent.click(screen.getByRole('combobox', { name: 'Role for Ana' }))
    await userEvent.click(await screen.findByRole('option', { name: 'Make owner…' }))
    expect(onMakeOwner).toHaveBeenCalledWith(ANA)
    expect(people.setLevel).not.toHaveBeenCalled()
  })
})
