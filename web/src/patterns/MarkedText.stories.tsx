import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, within } from 'storybook/test'
import { MarkedText } from './MarkedText'

const text =
  'Statement of work\n\nScope covers the migration of the reporting stack.\n\nThe renewal fee is 40 000 EUR per year, invoiced in January.\n\nEither party may end the agreement with 90 days notice.'
const start = text.indexOf('The renewal fee')

const meta = {
  title: 'Patterns/MarkedText',
  component: MarkedText,
  args: { text, mark: { start, end: start + 'The renewal fee is 40 000 EUR per year'.length } },
} satisfies Meta<typeof MarkedText>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByText(/renewal fee is 40 000 EUR/).tagName).toBe('MARK')
  },
}

export const NoMatch: Story = { args: { mark: null } }
