import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { PersonPicker, type PersonOption } from './PersonPicker'

const PEOPLE: PersonOption[] = [
  { id: 'u1', email: 'ada@example.com', name: 'Ada Lovelace' },
  { id: 'u2', email: 'grace@example.com', name: 'Grace Hopper' },
  { id: 'u3', email: 'linus@example.com', name: null },
  { id: 'u4', email: 'margaret@example.com', name: 'Margaret Hamilton' },
]

function searchPeople(term: string) {
  const needle = term.toLowerCase()
  return new Promise<PersonOption[]>((resolve) =>
    setTimeout(
      () =>
        resolve(
          PEOPLE.filter(
            (p) => p.email.includes(needle) || (p.name ?? '').toLowerCase().includes(needle),
          ),
        ),
      300,
    ),
  )
}

const meta = {
  title: 'Patterns/PersonPicker',
  component: PersonPicker,
  args: {
    id: 'person',
    'aria-label': 'Person',
    search: searchPeople,
    source: 'story-people',
    onChange: () => {},
  },
} satisfies Meta<typeof PersonPicker>

export default meta
type Story = StoryObj<typeof meta>

function ControlledPicker(args: Parameters<typeof PersonPicker>[0]) {
  const [value, setValue] = useState<PersonOption | null>(null)
  return <PersonPicker {...args} value={value} onChange={setValue} />
}

export const ChooseOne: Story = {
  render: (args) => <ControlledPicker {...args} />,
}

export const AddMemberWithInvite: Story = {
  args: {
    'aria-label': 'Add a member',
    placeholder: 'Add people by name or email',
    taken: (person) => (person.id === 'u2' ? 'Already a member' : null),
    invite: { domains: ['example.com'], onInvite: () => {} },
    nobodyMatches: 'No account matches. Type a full address to invite them.',
  },
}

export const BrowseOnOpen: Story = {
  args: { browse: true, source: 'story-browse' },
}

export const SearchFails: Story = {
  args: { search: () => Promise.reject(new Error('offline')), source: 'story-offline' },
}
