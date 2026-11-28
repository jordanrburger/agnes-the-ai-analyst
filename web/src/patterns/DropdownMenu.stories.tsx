import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { Button } from '@keboola/design'
import { DropdownMenu } from './DropdownMenu'

const meta = {
  title: 'Patterns/DropdownMenu',
  component: DropdownMenu,
} satisfies Meta<typeof DropdownMenu>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {
  render: () => (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="secondary">
          Status: Draft
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start">
        <DropdownMenu.Item onSelect={fn()}>Mark as final</DropdownMenu.Item>
        <DropdownMenu.Item onSelect={fn()}>Set a review date…</DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu>
  ),
}
