import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { DebouncedSearchInput } from './DebouncedSearchInput'

const meta = {
  title: 'Patterns/DebouncedSearchInput',
  component: DebouncedSearchInput,
  args: { q: undefined, label: 'Search artifacts', placeholder: 'Search titles and text' },
} satisfies Meta<typeof DebouncedSearchInput>

export default meta
type Story = StoryObj<typeof meta>

function Demo(args: Parameters<typeof DebouncedSearchInput>[0]) {
  const [q, setQ] = useState<string | undefined>(undefined)
  return (
    <div role="search" className="fbar__search">
      <DebouncedSearchInput {...args} q={q} onCommit={setQ} />
      <p className="muted">Committed: {q || 'nothing yet'}</p>
    </div>
  )
}

export const Default: Story = {
  args: { onCommit: () => {} },
  render: (args) => <Demo {...args} />,
}

export const WithMaxLength: Story = {
  args: { onCommit: () => {}, maxLength: 20, label: 'Search with a 20-character limit' },
  render: (args) => <Demo {...args} />,
}
