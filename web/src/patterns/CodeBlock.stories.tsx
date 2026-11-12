import type { Meta, StoryObj } from '@storybook/react-vite'
import { CodeBlock } from './CodeBlock'

const SQL = `SELECT o.order_date,
       COUNT(*)                        AS orders,
       SUM(o.amount * fx.rate_to_usd)  AS revenue_usd
FROM orders o
JOIN fx_rate fx ON fx.currency = o.currency AND fx.day = o.order_date
WHERE o.order_date >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL 3 MONTH
GROUP BY 1
ORDER BY 1`

const meta = {
  title: 'Patterns/CodeBlock',
  component: CodeBlock,
  args: { code: SQL, label: 'SQL template' },
} satisfies Meta<typeof CodeBlock>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Narrow: Story = {
  decorators: [
    (Story) => (
      <div style={{ maxWidth: 320 }}>
        <Story />
      </div>
    ),
  ],
}

export const Long: Story = {
  args: {
    label: 'SQL template',
    code: Array.from(
      { length: 40 },
      (_, n) =>
        `step_${n} AS (SELECT session_id, MIN(event_ts) AS reached_${n} FROM events GROUP BY 1),`,
    ).join('\n'),
  },
}

export const ComparedWithPrevious: Story = {
  args: {
    label: 'Policy SQL, changes since the previous version',
    compareTo: `SELECT *
FROM invoices
WHERE cost_center = $user_email`,
    code: `SELECT * EXCLUDE (email)
FROM invoices
WHERE list_contains($user_groups, cost_center)`,
  },
}
