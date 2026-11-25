import type { Meta, StoryObj } from '@storybook/react-vite'
import { PersonAvatar } from './PersonAvatar'

const PEOPLE = [
  { name: 'Dana Lee', email: 'dana.lee@example.com' },
  { name: 'Marek Novak', email: 'marek.novak@example.com' },
  { name: 'Ana Ruiz', email: 'ana.ruiz@example.com' },
  { name: 'Tom Berg', email: 'tom.berg@example.com' },
  { email: 'jiri.svec@example.com' },
]

const meta = {
  title: 'Patterns/PersonAvatar',
  component: PersonAvatar,
  args: { user: PEOPLE[0]!, size: 32 },
} satisfies Meta<typeof PersonAvatar>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Sizes: Story = {
  render: () => (
    <div style={{ display: 'grid', gap: 12 }}>
      {PEOPLE.map((user) => (
        <div key={user.email} style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          {[16, 20, 24, 32, 48].map((size) => (
            <PersonAvatar key={size} user={user} size={size} />
          ))}
          <span>{user.name ?? user.email}</span>
        </div>
      ))}
    </div>
  ),
}
