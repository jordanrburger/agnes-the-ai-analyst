import { Button, Checkbox } from '@keboola/design'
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
        <Button type="button" variant="invisible">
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

export const Large: Story = {
  args: {
    size: 'large',
    title: 'New agent',
    body: 'A large dialog holds a picker with a list beside the chosen item. On a phone it fills the screen.',
  },
}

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

export const WithCheckboxes: Story = {
  args: {
    title: 'Artifact audience',
    body: 'Choose the groups whose members may open this artifact.',
    children: (
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
        {sampleGroups.map((group, index) => (
          <li key={group}>
            <Checkbox defaultChecked={index === 0}>{group}</Checkbox>
          </li>
        ))}
      </ul>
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
