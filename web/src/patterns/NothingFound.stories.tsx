import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { expect, fn, within } from 'storybook/test'
import { NothingFound } from './NothingFound'

const meta = {
  title: 'Patterns/NothingFound',
  component: NothingFound,
  args: { filtered: false, where: 'in Library', onClear: fn() },
} satisfies Meta<typeof NothingFound>

export default meta
type Story = StoryObj<typeof meta>

export const SearchOnly: Story = {
  args: { term: 'zzzz' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByText('zzzz').parentElement).toHaveTextContent(
      'Nothing matches “zzzz” in Library.',
    )
    await expect(canvas.getByRole('button', { name: 'Clear search' })).toBeInTheDocument()
  },
}

export const SearchAndFilters: Story = {
  args: { term: 'board', filtered: true },
}

export const RemovingOneFilterHelps: Story = {
  args: {
    term: 'board',
    filtered: true,
    relax: { label: '“Kind: App”', total: 4, onRelax: fn() },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(
      canvas.getByRole('button', { name: 'Remove “Kind: App” — shows 4' }),
    ).toBeInTheDocument()
    await expect(canvas.queryByRole('button', { name: /^Clear/ })).toBeNull()
  },
}

export const WithQuietExtras: Story = {
  args: {
    term: 'finance',
    more: (
      <>
        <Button type="button" variant="invisible" size="small">
          Show 3 in All
        </Button>
        <Button type="button" variant="invisible" size="small">
          Search Plugins
        </Button>
      </>
    ),
  },
}
