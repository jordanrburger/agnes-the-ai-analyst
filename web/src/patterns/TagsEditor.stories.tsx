import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { TagPicker, TagsEditor } from './TagsEditor'

const counts = [
  { tag: 'finance', count: 4 },
  { tag: 'q4', count: 2 },
  { tag: 'board', count: 1 },
]

const meta = {
  title: 'Patterns/TagsEditor',
  component: TagsEditor,
  args: {
    value: ['finance'],
    tagCounts: counts,
    onChange: () => Promise.resolve(),
  },
} satisfies Meta<typeof TagsEditor>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const PickerOnly: Story = {
  render: () => (
    <TagPicker
      tagCounts={counts}
      selected={['q4']}
      onToggle={() => {}}
      trigger={
        <Button type="button" variant="secondary" size="small">
          Tag
        </Button>
      }
    />
  ),
}
