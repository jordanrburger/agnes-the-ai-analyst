import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { LoadMoreOnScroll } from './LoadMoreOnScroll'

const meta = {
  title: 'Patterns/LoadMoreOnScroll',
  component: LoadMoreOnScroll,
  args: { busy: false, auto: false, onLoad: fn() },
} satisfies Meta<typeof LoadMoreOnScroll>

export default meta
type Story = StoryObj<typeof meta>

export const ByHand: Story = {}

export const Loading: Story = { args: { busy: true } }

export const Automatic: Story = { args: { auto: true } }
