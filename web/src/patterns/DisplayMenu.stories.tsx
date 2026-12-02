import { RadioGroup, Switch } from '@keboola/design'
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

const WHO = { all: 'Whole company', mine: 'My unit' } as const

type Who = keyof typeof WHO

const LIGHTS = [
  { key: 'leads', label: 'Leads', help: 'Everyone someone reports to.' },
  { key: 'agents', label: 'Agents', help: 'The agents you can see.' },
] as const

function WithSectionsDemo() {
  const [who, setWho] = useState<Who>('mine')
  const [light, setLight] = useState<string | undefined>(undefined)
  const lit = LIGHTS.find((option) => option.key === light)
  return (
    <div style={{ display: 'flex', justifyContent: 'flex-end', minHeight: 420 }}>
      <DisplayMenu
        summary={[WHO[who], lit?.label].filter(Boolean).join(' · ')}
        sections={[
          {
            key: 'who',
            label: 'Who',
            content: (
              <RadioGroup<Who> aria-label="Who" value={who} onValueChange={setWho}>
                <RadioGroup.Item value="all">Whole company</RadioGroup.Item>
                <RadioGroup.Item value="mine">My unit</RadioGroup.Item>
              </RadioGroup>
            ),
          },
          {
            key: 'light',
            label: 'Light up',
            content: LIGHTS.map((option) => (
              <Switch
                key={option.key}
                checked={light === option.key}
                description={option.help}
                onCheckedChange={(on: boolean) => setLight(on ? option.key : undefined)}
              >
                {option.label}
              </Switch>
            )),
          },
        ]}
        grouping={{
          label: 'Levels shown',
          items: [
            { value: '3', label: '3 levels' },
            { value: '4', label: '4 levels' },
          ],
          value: '3',
          onChange: noop,
        }}
        changed={who !== 'mine' || light !== undefined}
        onReset={() => {
          setWho('mine')
          setLight(undefined)
        }}
      />
    </div>
  )
}

export const WithSections: Story = {
  render: () => <WithSectionsDemo />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: /^Display · My unit/ }))
    const body = within(document.body)
    await expect(body.getByRole('group', { name: 'Light up' })).toBeInTheDocument()
    await userEvent.click(body.getByRole('switch', { name: /^Leads/ }))
    await expect(
      within(canvasElement).getByRole('button', { name: /^Display · My unit · Leads/ }),
    ).toBeInTheDocument()
  },
}
