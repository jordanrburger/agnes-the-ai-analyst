import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { ConfirmAction } from './ConfirmAction'
import { dialogDocs, samplePackage } from './fixtures/dialogs'

const meta = {
  title: 'Patterns/ConfirmAction',
  component: ConfirmAction,
  parameters: dialogDocs,
  args: {
    open: true,
    title: `Delete ${samplePackage.name}?`,
    body: 'Groups granted this package lose access to its tables. This cannot be undone.',
    confirmLabel: 'Delete package',
    busyLabel: 'Deleting…',
    busy: false,
    onCancel: fn(),
    onConfirm: fn(),
  },
} satisfies Meta<typeof ConfirmAction>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithDetails: Story = {
  args: {
    children: (
      <section aria-label="What is affected">
        <ul className="tw:m-0 tw:pl-5">
          {samplePackage.tables.map((table) => (
            <li key={table}>{table}</li>
          ))}
        </ul>
      </section>
    ),
  },
}

export const Busy: Story = {
  args: { busy: true },
}

export const LoadingDetails: Story = {
  args: {
    tone: 'primary',
    title: 'Activate version 4?',
    body: 'This version will run with your rights: 3 steps, when someone fills in its form.',
    confirmLabel: 'Activate version 4',
    loading: 'Checking whether this version is ready…',
  },
}

export const ConfirmDisabled: Story = {
  args: {
    title: 'Revoke token?',
    body: 'Type the token name to confirm.',
    confirmLabel: 'Revoke',
    confirmDisabled: true,
  },
}

export const PrimaryTone: Story = {
  args: {
    tone: 'primary',
    title: 'Publish Marketing analytics?',
    body: 'Every member of the granted groups will see the package in their stack.',
    confirmLabel: 'Publish',
    busyLabel: 'Publishing…',
  },
}

export const OpenedFromTrigger: Story = {
  args: { open: false },
  render: function Render(args) {
    const [open, setOpen] = useState(args.open)
    return (
      <>
        <Button variant="danger" onClick={() => setOpen(true)}>
          Delete package
        </Button>
        <ConfirmAction
          {...args}
          open={open}
          onCancel={() => {
            setOpen(false)
            args.onCancel()
          }}
          onConfirm={() => {
            setOpen(false)
            args.onConfirm()
          }}
        />
      </>
    )
  },
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Delete package' }))
    const dialog = within(document.body).getByRole('dialog', { name: /Delete Sales orders/ })
    await expect(dialog).toBeVisible()
  },
}

export const DisabledUntilFilled: Story = {
  args: {
    confirmDisabled: true,
    confirmDisabledReason: 'Type a reason first',
    tone: 'primary',
  },
}
