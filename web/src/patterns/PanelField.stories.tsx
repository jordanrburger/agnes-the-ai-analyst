import type { Meta, StoryObj } from '@storybook/react-vite'
import { EditableText, PanelField } from './PanelField'

const meta = {
  title: 'Patterns/PanelField',
  component: PanelField,
  args: {
    label: 'What I do',
    children: (
      <p className="agent-panel-field__text" data-tone="lead">
        Checks every morning that the overnight syncs landed and flags stale tables.
      </p>
    ),
  },
} satisfies Meta<typeof PanelField>

export default meta
type Story = StoryObj<typeof meta>

export const ReadOnly: Story = {}

export const WithHint: Story = {
  args: {
    label: 'Asks before',
    hint: 'Applies to you only.',
    children: <p className="agent-panel-field__text">Anything that changes data</p>,
  },
}

export const Editable: Story = {
  render: () => (
    <div className="agent-panel-compact" style={{ width: 296 }}>
      <EditableText
        id="story-instructions"
        label="Instructions"
        value={
          'You monitor data freshness for the platform team.\n\nEvery morning, check the last successful sync of each registered table against its schedule.'
        }
        placeholder="Add what this agent does and how"
        lines={{ min: 4, max: 14 }}
        tone="body"
        onSave={() => Promise.resolve()}
      />
    </div>
  ),
}
