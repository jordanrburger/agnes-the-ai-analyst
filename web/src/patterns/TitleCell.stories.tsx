import { Badge, Table } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { TitleCell } from './TitleCell'

const meta = {
  title: 'Patterns/TitleCell',
  component: TitleCell,
  parameters: { layout: 'padded' },
  args: {
    href: '/admin/improvement/proposals/p-1',
    title: 'Opportunity table: the is_won flag is set by the sales admin, not by stage',
  },
  decorators: [
    (Story) => (
      <div className="data-table-wrap" style={{ width: 560 }}>
        <table className="index-table">
          <Table.Body>
            <Table.Row>
              <Table.Cell>
                <Story />
              </Table.Cell>
              <Table.Cell>Corrected by 3 people in 4 conversations</Table.Cell>
              <Table.Cell>Data readers</Table.Cell>
              <Table.Cell>12 Oct 2026</Table.Cell>
            </Table.Row>
          </Table.Body>
        </table>
      </div>
    ),
  ],
} satisfies Meta<typeof TitleCell>

export default meta
type Story = StoryObj<typeof meta>

export const TitleOnly: Story = {}

export const WithBadgeAndDescription: Story = {
  args: {
    badge: (
      <Badge variant="pill" color="blue-inverse">
        Memory · Update
      </Badge>
    ),
    description:
      'An opportunity counts as won only when is_won is true; the Closed Won stage alone does not mean the deal was won, because sales admins set the flag after the contract is countersigned.',
  },
}

export const MarkAfterTheTitle: Story = {
  args: {
    title: 'Orders table: amounts carry no currency and recent rows are missing for one region',
    after: (
      <Badge variant="pill" color="blue-inverse">
        2 similar
      </Badge>
    ),
    description:
      'Amounts in orders carry no currency column, so mixed currencies are summed as one.',
  },
}

export const EmptyDescription: Story = {
  args: { description: '   ' },
}

export const WithoutLink: Story = {
  args: {
    href: undefined,
    title: 'Hidden artifact',
    description: 'Document · art_7f3c2a',
  },
}
