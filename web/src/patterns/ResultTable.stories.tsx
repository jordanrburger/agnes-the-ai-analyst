import type { Meta, StoryObj } from '@storybook/react-vite'
import { ResultTable } from './ResultTable'

const COLUMNS = ['invoice_id', 'cost_center', 'email', 'amount', 'paid_at']

const ROWS = [
  ['INV-1001', 'finance', 'a1b2c3d4e5f6', 1200.5, '2026-09-30T10:00:00Z'],
  ['INV-1002', 'finance', 'f6e5d4c3b2a1', 87, null],
  ['INV-1003', 'finance', '9a8b7c6d5e4f', 4300, '2026-10-02T08:15:00Z'],
]

const meta = {
  title: 'Patterns/ResultTable',
  component: ResultTable,
  args: {
    label: 'Rows this person sees',
    columns: COLUMNS,
    rows: ROWS,
  },
} satisfies Meta<typeof ResultTable>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithCaption: Story = {
  args: { caption: '3 of 340 rows visible' },
}

export const ChangedCells: Story = {
  args: {
    caption: '3 of 340 rows visible · email masked',
    changed: (_row, column) => column === 2,
    changedLabel: 'masked',
  },
}

export const RemovedRowsAndColumns: Story = {
  args: {
    label: 'Sample rows before and after the policy',
    caption: '2 of 3 rows visible · 1 sample row hidden from them, struck through below',
    columns: [...COLUMNS, 'ssn'],
    rows: ROWS.map((row) => [...row, '—']),
    changed: (row, column) => row !== 1 && column === 2,
    changedLabel: 'changed by the policy',
    removedRow: (row) => row === 1,
    removedColumn: (column) => column === 5,
    removedLabel: 'hidden from this persona',
  },
}

export const Empty: Story = {
  args: { rows: [], empty: 'This person sees no rows.' },
}

export const WideAndLong: Story = {
  args: {
    columns: Array.from({ length: 14 }, (_, n) => `column_${n}`),
    rows: Array.from({ length: 6 }, (_, r) =>
      Array.from({ length: 14 }, (_, c) =>
        c === 3
          ? { nested: { row: r, tags: ['a', 'b'] } }
          : `value ${r}.${c} with some longer text`,
      ),
    ),
  },
}
