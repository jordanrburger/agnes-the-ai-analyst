import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { StateView } from './StateView'

const meta = {
  title: 'Patterns/StateView',
  component: StateView,
  parameters: { layout: 'padded' },
  args: {
    state: 'empty',
    message: 'No data packages yet.',
  },
} satisfies Meta<typeof StateView>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Loading: Story = {
  args: { state: 'loading', message: 'Loading data packages…' },
}

export const EmptyWithAction: Story = {
  args: {
    state: 'empty',
    message: 'No data packages yet. Bundle tables into a package to grant them to a group.',
    action: <Button>New package</Button>,
  },
}

export const NothingFound: Story = {
  args: { state: 'nothing_found', message: 'No packages match “Marketing analytics”.' },
}

export const NotFound: Story = {
  args: { state: 'not_found', message: 'This package no longer exists.' },
}

export const Blocked: Story = {
  args: {
    state: 'blocked',
    message: 'Data packages need the Postgres app-state backend on this instance.',
  },
}

export const Failed: Story = {
  args: {
    state: 'failed',
    message: 'Could not load data packages. The server returned 500.',
    action: <Button variant="secondary">Retry</Button>,
  },
}

export const AsTableRow: Story = {
  args: { state: 'nothing_found', message: 'No tables match the filter.', asRow: { colSpan: 3 } },
  decorators: [
    (Story) => (
      <table className="tw:w-full">
        <thead>
          <tr>
            <th>Table</th>
            <th>Package</th>
            <th>Owner</th>
          </tr>
        </thead>
        <tbody>
          <Story />
        </tbody>
      </table>
    ),
  ],
}
