import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import {
  ExclusiveFacetFilter,
  FacetChips,
  FacetFilter,
  FacetToggle,
  FilterTabs,
  useFacetMenu,
} from './FacetFilter'
import { applyFacets, countText, type ExclusiveFacet, type FacetSelection } from './facets'
import { personLabel } from './personLabel'
import {
  DATASETS,
  DATASET_FACETS,
  REGION_FACET,
  STATUS_FACET,
  type Dataset,
} from './fixtures/catalog'

type FacetFilterArgs = Parameters<typeof FacetFilter<Dataset>>[0]

function ControlledFilter(args: FacetFilterArgs) {
  const [selection, setSelection] = useState<FacetSelection>(args.selection)
  return (
    <div className="fbar" style={{ justifyContent: 'flex-end' }}>
      <FacetFilter<Dataset>
        {...args}
        selection={selection}
        onChange={(next) => {
          setSelection(next)
          args.onChange(next)
        }}
      />
    </div>
  )
}

function FilterWithChips({
  initial,
  onChange,
}: {
  initial: FacetSelection
  onChange: (next: FacetSelection) => void
}) {
  const menu = useFacetMenu()
  const [selection, setSelection] = useState<FacetSelection>(initial)
  const update = (next: FacetSelection) => {
    setSelection(next)
    onChange(next)
  }
  const visible = applyFacets(DATASETS, DATASET_FACETS, selection)
  return (
    <>
      <div className="fbar" role="group" aria-label="Filter datasets">
        <span className="fbar__count" role="status" style={{ flex: 1 }}>
          {countText(visible.length, DATASETS.length, 'dataset')}
        </span>
        <FacetFilter<Dataset>
          label="Filter datasets"
          facets={DATASET_FACETS}
          rows={DATASETS}
          selection={selection}
          onChange={update}
          menu={menu}
        />
      </div>
      <FacetChips
        facets={DATASET_FACETS}
        selection={selection}
        onChange={update}
        onEdit={menu.openAt}
      />
    </>
  )
}

function ControlledExclusive({
  facet,
  variant,
  onChange,
}: {
  facet: ExclusiveFacet
  variant: 'segmented' | 'cards'
  onChange: (next: string) => void
}) {
  const [value, setValue] = useState(facet.defaultValue)
  return (
    <ExclusiveFacetFilter
      facet={facet}
      value={value}
      variant={variant}
      onChange={(next) => {
        setValue(next)
        onChange(next)
      }}
    />
  )
}

function ControlledToggle({ onChange }: { onChange: (pressed: boolean) => void }) {
  const [pressed, setPressed] = useState(false)
  return (
    <div className="fbar">
      <FacetToggle
        label="Live data"
        count={4}
        pressed={pressed}
        onChange={(next) => {
          setPressed(next)
          onChange(next)
        }}
      />
    </div>
  )
}

const TABS = [
  { value: 'all', label: 'All', count: DATASETS.length },
  { value: 'local', label: 'Local' },
  { value: 'remote', label: 'Remote' },
]

function ControlledTabs({ onChange }: { onChange: (value: string) => void }) {
  const [value, setValue] = useState('all')
  return (
    <FilterTabs
      label="Dataset mode"
      tabs={TABS}
      value={value}
      onChange={(next) => {
        setValue(next)
        onChange(next)
      }}
    />
  )
}

const meta = {
  title: 'Patterns/FacetFilter',
  component: FacetFilter<Dataset>,
  args: {
    label: 'Filter datasets',
    facets: DATASET_FACETS,
    rows: DATASETS,
    selection: {},
    onChange: fn(),
  },
  render: (args) => <ControlledFilter {...args} />,
} satisfies Meta<typeof FacetFilter<Dataset>>

export default meta
type Story = StoryObj<typeof meta>

export const Default: Story = {}

export const Disabled: Story = {
  args: { disabled: true },
}

export const LoadingOptions: Story = {
  args: { loading: true },
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Filter' }))
    const menu = within(document.body).getByRole('menu')
    await expect(menu).toHaveAttribute('aria-busy', 'true')
    await expect(within(menu).getByRole('status')).toBeInTheDocument()
  },
}

export const RetryOptions: Story = {
  args: { onOptionsRetry: fn() },
  play: async ({ args, canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Filter' }))
    const menu = within(document.body).getByRole('menu')
    await userEvent.click(within(menu).getByRole('button', { name: 'Try again' }))
    await expect(args.onOptionsRetry).toHaveBeenCalledOnce()
  },
}

export const MenuOpen: Story = {
  play: async () => {
    const body = within(document.body)
    await userEvent.click(body.getByRole('button', { name: /Filter/ }))
    await userEvent.click(await body.findByRole('button', { name: /Domain/ }))
    await expect(body.getByRole('checkbox', { name: 'Marketing' })).toBeVisible()
  },
}

export const WithSelection: Story = {
  args: { selection: { domain: ['Sales', 'Finance'], mode: ['local'] } },
}

export const CategorySearch: Story = {
  args: { facets: [...DATASET_FACETS, REGION_FACET] },
  play: async () => {
    const body = within(document.body)
    await userEvent.click(body.getByRole('button', { name: /Filter/ }))
    await userEvent.click(await body.findByRole('button', { name: /Region/ }))
    await userEvent.type(body.getByRole('searchbox', { name: 'Search Region options' }), 'land')
  },
}

export const ServerCounts: Story = {
  args: {
    rows: DATASETS.slice(0, 2),
    facets: [
      {
        ...DATASET_FACETS[0]!,
        counts: { Sales: 120, Finance: 48, Marketing: 7, Operations: 0 },
      },
      ...DATASET_FACETS.slice(1),
    ],
  },
  play: async () => {
    const body = within(document.body)
    await userEvent.click(body.getByRole('button', { name: /Filter/ }))
    await userEvent.click(await body.findByRole('button', { name: /Domain/ }))
    await expect(body.getByRole('checkbox', { name: /Marketing/ })).toBeVisible()
  },
}

const LARGE_FACET = {
  key: 'large',
  label: 'Large',
  description: 'Tables with more than a million rows.',
  values: (row: Dataset) => (row.rows > 1_000_000 ? ['large'] : []),
  options: ['large'],
  toggle: true,
}

export const OnOffRow: Story = {
  args: { facets: [...DATASET_FACETS, LARGE_FACET], counts: true },
  play: async () => {
    const body = within(document.body)
    await userEvent.click(body.getByRole('button', { name: /Filter/ }))
    const row = await body.findByRole('checkbox', { name: 'Large' })
    await expect(row).toHaveAccessibleDescription('Tables with more than a million rows.')
    await userEvent.click(row)
    await expect(row).toBeChecked()
  },
}

export const WithChips: Story = {
  render: (args) => (
    <FilterWithChips
      initial={{ domain: ['Marketing'], tags: ['campaigns', 'core', 'daily', 'events'] }}
      onChange={args.onChange}
    />
  ),
}

export const ChipReopensCategory: Story = {
  render: (args) => (
    <FilterWithChips initial={{ owner: ['jane.doe@example.com'] }} onChange={args.onChange} />
  ),
  play: async () => {
    const body = within(document.body)
    await userEvent.click(body.getByRole('button', { name: /Edit filter — Owner/ }))
    await expect(body.getByRole('checkbox', { name: 'jane.doe@example.com' })).toBeChecked()
  },
}

const OWNER_NAMES: Record<string, string> = {
  'jane.doe@example.com': 'Jane Doe',
  'john.smith@example.com': 'John Smith',
  'alex.taylor@example.com': 'Alex Taylor',
  'sam.lee@example.com': 'Sam Lee',
}

export const ValuesShownByName: Story = {
  args: {
    facets: [
      {
        key: 'owner',
        label: 'Owner',
        values: (d: Dataset) => [d.owner],
        options: ['former-owner-a', 'former-owner-b'],
        display: (id: string) => personLabel({ id, name: OWNER_NAMES[id] }),
        valueInTitle: true,
      },
    ],
  },
  play: async () => {
    const body = within(document.body)
    await userEvent.click(body.getByRole('button', { name: /Filter/ }))
    await userEvent.click(await body.findByRole('button', { name: /Owner/ }))
    await expect(body.getByRole('checkbox', { name: 'Jane Doe' })).toBeVisible()
    await expect(body.getAllByRole('checkbox', { name: 'Deleted user' })).toHaveLength(2)
    await expect(body.getByTitle('former-owner-a')).toHaveTextContent('Deleted user')
  },
}

export const ExclusiveSegmented: Story = {
  render: (args) => (
    <ControlledExclusive
      facet={STATUS_FACET}
      variant="segmented"
      onChange={(next) => args.onChange({ [STATUS_FACET.key]: [next] })}
    />
  ),
}

export const ExclusiveCards: Story = {
  render: (args) => (
    <ControlledExclusive
      facet={STATUS_FACET}
      variant="cards"
      onChange={(next) => args.onChange({ [STATUS_FACET.key]: [next] })}
    />
  ),
}

export const Toggle: Story = {
  render: (args) => (
    <ControlledToggle onChange={(pressed) => args.onChange(pressed ? { live: ['1'] } : {})} />
  ),
  play: async ({ canvasElement }) => {
    const toggle = within(canvasElement).getByRole('button', { name: /Live data/ })
    await userEvent.click(toggle)
    await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  },
}

export const Tabs: Story = {
  render: (args) => <ControlledTabs onChange={(next) => args.onChange({ mode: [next] })} />,
  play: async ({ canvasElement }) => {
    const remote = within(canvasElement).getByRole('radio', { name: /Remote/ })
    await userEvent.click(remote)
    await expect(remote).toHaveAttribute('aria-checked', 'true')
  },
}

function ViewConditions({ onChange }: { onChange: (next: FacetSelection) => void }) {
  const menu = useFacetMenu()
  const [selection, setSelection] = useState<FacetSelection>({ domain: ['Sales'] })
  const update = (next: FacetSelection) => {
    setSelection(next)
    onChange(next)
  }
  return (
    <div className="fbar-viewbar" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <FacetChips
        facets={DATASET_FACETS}
        selection={selection}
        onChange={update}
        onEdit={menu.openAt}
        clearAll={false}
      />
      <FacetFilter<Dataset>
        label="Filter datasets"
        facets={DATASET_FACETS}
        rows={DATASETS}
        selection={selection}
        onChange={update}
        menu={menu}
        trigger="add"
      />
    </div>
  )
}

export const AddTrigger: Story = {
  render: (args) => <ViewConditions onChange={args.onChange} />,
  play: async ({ canvasElement }) => {
    const add = within(canvasElement).getByRole('button', { name: 'Add filter' })
    await userEvent.click(add)
    await expect(within(document.body).getByRole('menu')).toBeVisible()
  },
}

function IconConditions({ onChange }: { onChange: (next: FacetSelection) => void }) {
  const [selection, setSelection] = useState<FacetSelection>({})
  const update = (next: FacetSelection) => {
    setSelection(next)
    onChange(next)
  }
  return (
    <FacetFilter<Dataset>
      label="Filter datasets"
      facets={DATASET_FACETS}
      rows={DATASETS}
      selection={selection}
      onChange={update}
      trigger="icon"
    />
  )
}

export const IconTrigger: Story = {
  render: (args) => <IconConditions onChange={args.onChange} />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Filter' }))
    await expect(within(document.body).getByRole('menu')).toBeVisible()
  },
}

function OneFacetConditions({ onChange }: { onChange: (next: FacetSelection) => void }) {
  const [selection, setSelection] = useState<FacetSelection>({})
  const update = (next: FacetSelection) => {
    setSelection(next)
    onChange(next)
  }
  return (
    <FacetFilter<Dataset>
      label="Filter datasets"
      facets={DATASET_FACETS.slice(0, 1)}
      rows={DATASETS}
      selection={selection}
      onChange={update}
      trigger="icon"
    />
  )
}

export const OneFacetOpensItsOptions: Story = {
  render: (args) => <OneFacetConditions onChange={args.onChange} />,
  play: async ({ canvasElement }) => {
    await userEvent.click(within(canvasElement).getByRole('button', { name: 'Filter' }))
    await expect(within(document.body).getByRole('menu')).toHaveClass('fbar-menu--single')
  },
}
