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
      <table className="index-table">
        <Table.Body>
          <Table.Row>
            <Table.Cell style={{ width: 420 }}>
              <Story />
            </Table.Cell>
            <Table.Cell>Other columns</Table.Cell>
          </Table.Row>
        </Table.Body>
      </table>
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

export const EmptyDescription: Story = {
  args: { description: '   ' },
}
