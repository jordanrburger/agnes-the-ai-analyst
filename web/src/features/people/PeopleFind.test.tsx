import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { peopleApi } from './api'
import type { UnitNode } from './model'
import { FIND_LABEL, FIND_NOTHING, PeopleFind } from './PeopleFind'

type SearchReply = Awaited<ReturnType<typeof peopleApi.search>>
type GroupsReply = Awaited<ReturnType<typeof peopleApi.groups>>

const unit = (path: string[]): UnitNode => ({
  name: path[path.length - 1] ?? '',
  unit_path: path,
  member_count: 3,
  agent_count: 0,
  children: [],
})

const UNITS = [{ ...unit(['Analytics']), children: [unit(['Analytics', 'Anatomy lab'])] }]

function answer(
  people: { email: string; name: string }[],
  groups: { id: string; label: string }[],
) {
  vi.spyOn(peopleApi, 'search').mockResolvedValue({
    data: people.map((p) => ({ kind: 'person', key: p.email, ...p })),
  } as unknown as SearchReply)
  vi.spyOn(peopleApi, 'groups').mockResolvedValue({
    data: groups.map((g) => ({ ...g, member_count: 4 })),
  } as unknown as GroupsReply)
}

function mount() {
  const picked = { onPerson: vi.fn(), onUnit: vi.fn(), onGroup: vi.fn() }
  function Harness() {
    const [q, setQ] = useState<string | undefined>(undefined)
    return <PeopleFind q={q} people units={UNITS} onQuery={setQ} {...picked} />
  }
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Harness />
    </QueryClientProvider>,
  )
  return { ...picked, box: screen.getByRole('combobox', { name: FIND_LABEL }) }
}

afterEach(() => vi.restoreAllMocks())

describe('the People find box', () => {
  it('picks a person, a unit or a group with the arrow keys and Enter', async () => {
    answer([{ email: 'ana@x.test', name: 'Ana Novak' }], [{ id: 'g1', label: 'Analysts' }])
    const user = userEvent.setup()
    const { box, onPerson, onUnit, onGroup } = mount()
    expect(box).toHaveAttribute('aria-expanded', 'false')

    await user.type(box, 'ana')
    const list = await screen.findByRole('listbox', { name: 'Matches' })
    await within(list).findByRole('option', { name: /Ana Novak/ })
    await within(list).findByRole('option', { name: /Analysts/ })
    expect(within(list).getAllByRole('option')).toHaveLength(4)
    expect(box).toHaveAttribute('aria-expanded', 'true')
    expect(box).toHaveAttribute('aria-controls', list.id)
    expect(
      within(screen.getByRole('group', { name: 'Units' })).getAllByRole('option'),
    ).toHaveLength(2)

    await user.keyboard('{ArrowDown}')
    const ana = screen.getByRole('option', { name: /Ana Novak/ })
    expect(box).toHaveAttribute('aria-activedescendant', ana.id)
    expect(ana).toHaveAttribute('aria-selected', 'true')
    expect(box).toHaveFocus()
    await user.keyboard('{Enter}')
    expect(onPerson).toHaveBeenCalledExactlyOnceWith('ana@x.test')
    expect(screen.queryByRole('listbox')).toBeNull()

    await user.keyboard('{ArrowDown}{ArrowDown}{ArrowDown}')
    expect(box).toHaveAttribute(
      'aria-activedescendant',
      screen.getByRole('option', { name: /Anatomy lab/ }).id,
    )
    await user.keyboard('{Enter}')
    expect(onUnit).toHaveBeenCalledExactlyOnceWith('Analytics / Anatomy lab')

    await user.keyboard('{ArrowUp}{Enter}')
    expect(onGroup).toHaveBeenCalledExactlyOnceWith('g1', 'Analysts')
  })

  it('closes on Escape and keeps the focus in the box', async () => {
    answer([{ email: 'ana@x.test', name: 'Ana Novak' }], [])
    const user = userEvent.setup()
    const { box } = mount()
    await user.type(box, 'ana')
    await screen.findByRole('listbox', { name: 'Matches' })
    await user.keyboard('{ArrowDown}')

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box).toHaveAttribute('aria-expanded', 'false')
    expect(box).not.toHaveAttribute('aria-activedescendant')
    expect(box).toHaveFocus()
    expect(box).toHaveValue('ana')

    await user.keyboard('{ArrowDown}')
    expect(await screen.findByRole('listbox', { name: 'Matches' })).toBeTruthy()
  })

  it('says so in words when nothing matches', async () => {
    answer([], [])
    const user = userEvent.setup()
    const { box } = mount()
    await user.type(box, 'zz')
    expect(await screen.findByText(FIND_NOTHING, { selector: 'p' })).toBeTruthy()
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box).toHaveAttribute('aria-expanded', 'false')
  })
})
