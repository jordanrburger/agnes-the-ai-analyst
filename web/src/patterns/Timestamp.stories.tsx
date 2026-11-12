import type { Meta, StoryObj } from '@storybook/react-vite'
import { Timestamp } from './Timestamp'

const meta = {
  title: 'Patterns/Timestamp',
  component: Timestamp,
  args: { now: new Date('2026-10-14T12:00:00Z') },
} satisfies Meta<typeof Timestamp>

export default meta
type Story = StoryObj<typeof meta>

export const Recent: Story = {
  args: { value: '2026-10-14T11:15:00Z' },
}

export const DaysAgo: Story = {
  args: { value: '2026-10-11T08:30:00Z' },
}

export const Older: Story = {
  args: { value: '2026-08-02T16:45:00Z' },
}

export const AlwaysAbsolute: Story = {
  args: { value: '2026-10-14T11:15:00Z', mode: 'absolute' },
}

export const CalendarDate: Story = {
  args: { value: '2026-09-30', dateOnly: true },
}

export const Missing: Story = {
  args: { value: null },
}
