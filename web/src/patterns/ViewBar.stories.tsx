import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, fn, userEvent, within } from 'storybook/test'
import { FacetChips, FacetFilter, useFacetMenu } from './FacetFilter'
import { appliedCount, type FacetSelection } from './facets'
import { DATASETS, DATASET_FACETS, type Dataset } from './fixtures/catalog'
import { ViewBar, type ViewBarActions, type ViewBarEditing } from './ViewBar'

const meta = {
  title: 'Patterns/ViewBar',
  component: ViewBar,
  args: {
    editing: null,
    takenNames: ['Sales reviews'],
    chips: null,
    hasChips: false,
    note: null,
    emptyHint: 'No filters yet. Use Filter to add some.',
    filter: null,
    tools: null,
    narrow: false,
    onCancel: fn(),
    onSubmit: fn(),
  },
} satisfies Meta<typeof ViewBar>

export default meta
type Story = StoryObj<typeof meta>

function Bar({
  initial,
  editing = null,
  open,
  saved,
}: {
  initial: FacetSelection
  editing?: ViewBarEditing | null
  open: boolean
  saved: boolean
}) {
  const menu = useFacetMenu()
  const [selection, setSelection] = useState<FacetSelection>(initial)
  const actions: ViewBarActions = {
    open,
    onSaveAs: fn(),
    onSave: saved ? fn() : undefined,
    onReset: saved ? fn() : undefined,
  }
  return (
    <ViewBar
      editing={editing}
      takenNames={['Sales reviews']}
      hasChips={appliedCount(selection) > 0}
      chips={
        <FacetChips
          facets={DATASET_FACETS}
          selection={selection}
          onChange={setSelection}
          onEdit={menu.openAt}
          clearAll={!editing}
        />
      }
      note={null}
      emptyHint="No filters yet. Use Filter to add some."
      actions={actions}
      filter={
        <FacetFilter<Dataset>
          label="Filter datasets"
          facets={DATASET_FACETS}
          rows={DATASETS}
          selection={selection}
          onChange={setSelection}
          menu={menu}
          trigger="add"
        />
      }
      tools={null}
      narrow={false}
      onCancel={fn()}
      onSubmit={fn()}
      onDelete={editing?.mode === 'edit' ? fn() : undefined}
    />
  )
}

export const Filtered: Story = {
  render: () => <Bar initial={{ domain: ['Sales'] }} open saved={false} />,
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByRole('button', { name: 'Save as view' })).toBeVisible()
  },
}

export const ChangedSavedView: Story = {
  render: () => <Bar initial={{ domain: ['Sales'] }} open saved />,
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await expect(canvas.getByRole('button', { name: 'Save view' })).toBeVisible()
    await expect(canvas.getByRole('button', { name: 'Save as new view' })).toBeVisible()
    await expect(canvas.getByRole('button', { name: 'Reset' })).toBeVisible()
  },
}

export const NoFiltersYet: Story = {
  render: () => <Bar initial={{}} open={false} saved={false} />,
  args: { hasChips: false },
}

export const NamingANewView: Story = {
  render: () => (
    <Bar initial={{ domain: ['Sales'] }} editing={{ mode: 'create' }} open saved={false} />
  ),
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.type(canvas.getByRole('textbox', { name: 'View name' }), 'Sales reviews')
    await expect(await canvas.findByRole('alert')).toHaveTextContent('already have a view')
  },
}

export const EditingASavedView: Story = {
  render: () => (
    <Bar
      initial={{ domain: ['Sales'] }}
      editing={{ mode: 'edit', view: { id: 'v1', name: 'Quarterly', description: 'Per quarter' } }}
      open
      saved
    />
  ),
}
