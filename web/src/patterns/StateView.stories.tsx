import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { KeyHints, listKeyHints, StateView } from './StateView'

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

export const PageNothingHere: Story = {
  args: {
    size: 'page',
    title: 'Nothing needs you right now',
    message:
      'Questions from your agents, approvals and access requests land here when they need you.',
  },
}

export const PageFirstRun: Story = {
  args: {
    size: 'page',
    title: 'No MCP sources yet',
    message: 'Connect your first server from the catalog, or add one by its URL.',
    action: <Button>Connect an MCP server</Button>,
  },
}

export const PageNothingSelected: Story = {
  args: {
    size: 'page',
    title: '3 unread updates',
    message: 'Pick one to read it here.',
    hint: <KeyHints hints={listKeyHints} />,
  },
}

export const KeyHintsUnderACard: Story = {
  render: () => (
    <KeyHints
      align="start"
      hints={[
        { keys: ['1'], label: 'Run' },
        { keys: ['2', 'Esc'], label: "Don't run" },
      ]}
    />
  ),
}

export const PageNothingFound: Story = {
  args: {
    state: 'nothing_found',
    size: 'page',
    title: 'Nothing matches these filters',
    message: 'Try a shorter search term, or take a filter off.',
    action: <Button variant="secondary">Clear search and filters</Button>,
  },
}

export const PageFailed: Story = {
  args: {
    state: 'failed',
    size: 'page',
    title: 'Could not load the Inbox',
    message: 'The server returned 500.',
    action: <Button variant="secondary">Try again</Button>,
  },
}

export const PageNotFoundAsWholePage: Story = {
  args: {
    state: 'not_found',
    size: 'page',
    titleAs: 'h1',
    title: 'This page doesn’t exist',
    message: 'The link may be old, or whatever it pointed to was renamed or deleted.',
  },
}
