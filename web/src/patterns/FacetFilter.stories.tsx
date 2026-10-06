import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { ExclusiveFacetFilter, FacetChips, FacetFilter, useFacetMenu } from './FacetFilter'
import { applyFacets, countText, type ExclusiveFacet, type FacetSelection } from './facets'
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
      controls="suggestion-list"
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
