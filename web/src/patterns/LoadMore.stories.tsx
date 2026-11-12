import type { Meta, StoryObj } from '@storybook/react-vite'
import { expect, fn, userEvent, within } from 'storybook/test'
import { LoadMore } from './LoadMore'

const meta = {
  title: 'Patterns/LoadMore',
  component: LoadMore,
  args: { hasMore: true, onLoad: fn(), shown: { count: 200, noun: 'events' } },
} satisfies Meta<typeof LoadMore>

export default meta
type Story = StoryObj<typeof meta>

export const More: Story = {
  play: async ({ args, canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Load more' }))
    await expect(args.onLoad).toHaveBeenCalled()
  },
}

export const Busy: Story = { args: { busy: true } }

export const AllLoaded: Story = { args: { hasMore: false } }

export const CustomLabel: Story = { args: { label: 'Older events', shown: undefined } }
