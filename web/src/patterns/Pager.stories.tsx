import type { Meta, StoryObj } from '@storybook/react-vite'
import { Pager } from './Pager'

const meta = {
  title: 'Patterns/Pager',
  component: Pager,
  args: { label: 'Release pages', page: 2, totalPages: 5 },
} satisfies Meta<typeof Pager>

export default meta
type Story = StoryObj<typeof meta>

export const Middle: Story = {}

export const FirstPage: Story = { args: { page: 1 } }

export const LastPage: Story = { args: { page: 5 } }

export const CustomLabels: Story = {
  args: { previousLabel: '← Newer', nextLabel: 'Older →' },
}

export const SinglePageDrawsNothing: Story = { args: { totalPages: 1 } }
