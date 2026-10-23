import { Select, Switch, TextInput } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { SettingGroup, SettingRow } from './SettingRow'

const meta = {
  title: 'Patterns/SettingRow',
  component: SettingRow,
  parameters: {
    docs: {
      description: {
        component:
          'One setting: a label, an optional one-line description of what it does, and its control. `inline` puts a switch, a small select or a button at the end of the row; `stacked` puts a text field or a wide select under the words. Rows in a section are separated by a hairline; `SettingGroup` gives a few rows a small heading ("Menu shortcuts"). A setting in a row applies the moment it changes (a toast says so, a failure reverts it and says why), so rows never sit above a Save button. Use it inside `SidePanelSection`, a sheet or a settings card instead of a checkbox with a grey hint paragraph under it. `control` gets `controlId` (put it on the input or switch, or the label points at nothing), `descriptionId` (for `aria-describedby`) and `labelId` (for a control made of several parts). Admin configuration with a reviewed save is `SettingsArea` (its rows are `ConfigRow`), not this.',
      },
    },
  },
  args: { label: 'Record who opens it', control: (): null => null } as never,
} satisfies Meta<typeof SettingRow>

export default meta
type Story = StoryObj<typeof meta>

function Rows() {
  const [on, setOn] = useState(true)
  const [mode, setMode] = useState('available')
  return (
    <SettingGroup title="For readers">
      <SettingRow
        label="Anyone who can open it may comment"
        description="Off: only commenters and editors may comment."
        control={({ controlId, descriptionId }) => (
          <Switch
            id={controlId}
            aria-describedby={descriptionId}
            checked={on}
            onCheckedChange={setOn}
          />
        )}
      />
      <SettingRow
        label="Presentation"
        description="Whether readers can turn this document into slides."
        control={({ controlId }) => (
          <Select
            id={controlId}
            value={mode}
            onValueChange={setMode}
            items={[
              { value: 'available', label: 'Available from the menu' },
              { value: 'start', label: 'Open as a presentation' },
              { value: 'off', label: 'Off' },
            ]}
          />
        )}
      />
      <SettingRow
        layout="stacked"
        label="Send reminders to"
        description="An agent that gets the expiry reminder, besides you."
        control={({ controlId }) => <TextInput id={controlId} placeholder="Pick an agent" />}
      />
    </SettingGroup>
  )
}

export const InASection: Story = { render: () => <Rows /> }

export const WithError: Story = {
  render: () => (
    <SettingRow
      layout="stacked"
      label="Valid until"
      error="Pick a date in the future."
      control={({ controlId }) => <TextInput id={controlId} />}
    />
  ),
}
