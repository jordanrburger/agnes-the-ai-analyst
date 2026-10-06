import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { dialogDocs } from './fixtures/dialogs'
import { ResultDialog } from './ResultDialog'

const meta = {
  title: 'Patterns/ResultDialog',
  component: ResultDialog,
  parameters: dialogDocs,
  args: {
    title: 'Token created',
    onClose: fn(),
    children: (
      <p className="tw:m-0">
        Copy the token now. It belongs to jane.doe@example.com and will not be shown again.
      </p>
    ),
  },
} satisfies Meta<typeof ResultDialog>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const CustomCloseLabel: Story = {
  args: {
    title: 'Import finished',
    closeLabel: 'Back to packages',
    children: (
      <ul className="tw:m-0 tw:pl-5">
        <li>Sales orders: 3 tables imported</li>
        <li>Marketing analytics: 2 tables imported</li>
        <li>1 table skipped because it already exists</li>
      </ul>
    ),
  },
}
