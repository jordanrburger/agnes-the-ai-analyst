import type { Meta, StoryObj } from '@storybook/react-vite'
import { Button } from '@keboola/design'
import { useState } from 'react'
import { fn } from 'storybook/test'
import { AppliedFilters } from './AppliedFilters'
import { FacetChips, useFacetMenu } from './FacetFilter'
import { appliedCount, type FacetSelection } from './facets'
import { DATASET_FACETS } from './fixtures/catalog'

const meta = {
  title: 'Patterns/AppliedFilters',
  component: AppliedFilters,
  args: { chips: null, hasChips: false },
} satisfies Meta<typeof AppliedFilters>

export default meta
type Story = StoryObj<typeof meta>

function Bar({ initial, saveable }: { initial: FacetSelection; saveable: boolean }) {
  const menu = useFacetMenu()
  const [selection, setSelection] = useState<FacetSelection>(initial)
  return (
    <AppliedFilters
      hasChips={appliedCount(selection) > 0}
      chips={
        <FacetChips
          facets={DATASET_FACETS}
          selection={selection}
          onChange={setSelection}
          onEdit={menu.openAt}
        />
      }
      end={
        saveable ? (
          <Button type="button" variant="secondary" size="small" onClick={fn()}>
            Save as view
          </Button>
        ) : null
      }
    />
  )
}

export const ChipsOnly: Story = {
  render: () => <Bar initial={{ domain: ['Sales'] }} saveable={false} />,
}

export const WithSaveAsView: Story = {
  render: () => <Bar initial={{ domain: ['Sales'], mode: ['local'] }} saveable />,
}

export const NoteWhenOnlyTheDisplayChanged: Story = {
  args: {
    note: 'Grouped by kind',
    end: (
      <Button type="button" variant="secondary" size="small">
        Save as view
      </Button>
    ),
  },
}
