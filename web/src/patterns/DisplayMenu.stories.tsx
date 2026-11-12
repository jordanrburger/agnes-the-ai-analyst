import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, userEvent, within } from 'storybook/test'
import { DisplayMenu, type DisplayLayout, type DisplayMenuProps } from './DisplayMenu'

const ORDERING = [
  { value: 'updated', label: 'Last edited' },
  { value: 'created', label: 'Created' },
  { value: 'title', label: 'Title' },
]

const GROUPING = [
  { value: 'none', label: 'No grouping' },
  { value: 'owner', label: 'Owner' },
  { value: 'status', label: 'Status' },
]

const FIELDS = [
  { key: 'status', label: 'Status' },
  { key: 'owner', label: 'Owner' },
  { key: 'tags', label: 'Tags' },
  { key: 'opens', label: 'Opens', hint: 'How often it was opened' },
]

function Interactive(props: DisplayMenuProps) {
  const [layout, setLayout] = useState<DisplayLayout>('list')
  const [ordering, setOrdering] = useState('updated')
  const [grouping, setGrouping] = useState('none')
  const [shown, setShown] = useState<string[]>(['status', 'owner'])
  const changed = layout !== 'list' || ordering !== 'updated' || grouping !== 'none'
  return (
    <div style={{ display: 'flex', justifyContent: 'flex-end', minHeight: 420 }}>
      <DisplayMenu
        {...props}
        layout={props.layout && { value: layout, onChange: setLayout }}
        ordering={props.ordering && { ...props.ordering, value: ordering, onChange: setOrdering }}
        grouping={props.grouping && { ...props.grouping, value: grouping, onChange: setGrouping }}
        fields={props.fields && { ...props.fields, shown, onChange: setShown }}
        changed={changed}
        onReset={() => {
          setLayout('list')
          setOrdering('updated')
          setGrouping('none')
        }}
      />
    </div>
  )
}

const noop = () => undefined

const meta = {
  title: 'Patterns/DisplayMenu',
  component: DisplayMenu,
  parameters: { chrome: 'admin' },
  args: {
    layout: { value: 'list', onChange: noop },
    ordering: { items: ORDERING, value: 'updated', onChange: noop },
    grouping: { items: GROUPING, value: 'none', onChange: noop },
    fields: { label: 'Show on each artifact', items: FIELDS, shown: [], onChange: noop },
  },
  render: (args) => <Interactive {...args} />,
} satisfies Meta<typeof DisplayMenu>

export default meta
type Story = StoryObj<typeof meta>

export const AllSections: Story = {
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: /Display/ }))
    await expect(within(document.body).getByText('Ordering')).toBeInTheDocument()
  },
}

export const OrderingOnly: Story = {
  args: { layout: undefined, grouping: undefined, fields: undefined },
}

export const OrderingAndLayout: Story = {
  args: { grouping: undefined, fields: undefined },
}

export const Disabled: Story = {
  args: { disabled: true },
}

export const IconOnly: Story = {
  args: { compact: true },
}
