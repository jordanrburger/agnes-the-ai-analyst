import type { Meta, StoryObj } from '@storybook/react-vite'
import { ApiError } from '../api/errors'
import { LoadFailed } from './LoadFailed'

const meta = {
  title: 'Patterns/LoadFailed',
  component: LoadFailed,
  parameters: { layout: 'padded' },
  args: {
    what: 'the runs',
    query: { error: new TypeError('Failed to fetch'), refetch: () => undefined },
  },
} satisfies Meta<typeof LoadFailed>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const ServerError: Story = {
  args: { query: { error: new ApiError('HTTP 500', 500), refetch: () => undefined } },
}

export const NoAccess: Story = {
  args: { query: { error: new ApiError('HTTP 403', 403), refetch: () => undefined } },
}

export const NotFound: Story = {
  args: {
    what: 'this workflow',
    query: { error: new ApiError('HTTP 404', 404), refetch: () => undefined },
  },
}
