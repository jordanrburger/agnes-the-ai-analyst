import { Button } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { fn } from 'storybook/test'
import { DialogHost, DialogShell } from './DialogShell'
import { dialogDocs, sampleGroups } from './fixtures/dialogs'

const meta = {
  title: 'Patterns/DialogShell',
  component: DialogShell,
  parameters: dialogDocs,
  args: {
    open: true,
    title: 'Rename package',
    body: 'The new name is shown to every member of the granted groups.',
    onDismiss: fn(),
    actions: (
      <>
        <Button type="button" variant="outline">
          Cancel
        </Button>
        <Button type="button" variant="primary">
          Save
        </Button>
      </>
    ),
  },
} satisfies Meta<typeof DialogShell>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const WithForm: Story = {
  args: {
    title: 'Grant package',
    body: 'Choose the group that should receive Sales orders.',
    children: (
      <label className="tw:flex tw:flex-col tw:gap-1">
        <span>Group</span>
        <select defaultValue={sampleGroups[0]}>
          {sampleGroups.map((group) => (
            <option key={group}>{group}</option>
          ))}
        </select>
      </label>
    ),
  },
}

export const TitleOnly: Story = {
  args: {
    title: 'Discard unsaved changes?',
    body: undefined,
  },
}

export const Closed: Story = {
  args: { open: false },
}

/** Inside another dialog: `DialogHost` names that dialog's top node, so the
 *  confirmation covers the screen rather than the dialog's scrolling body. */
export const InsideAnotherDialog: Story = {
  render: (args) => {
    const host = typeof document === 'undefined' ? null : document.body
    return (
      <DialogHost host={host}>
        <DialogShell {...args} />
      </DialogHost>
    )
  },
}
