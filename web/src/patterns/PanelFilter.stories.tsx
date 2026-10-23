import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import type { FacetSelection } from './facets'
import { PanelFilter } from './PanelFilter'

interface Row {
  status: string
}

const rows: Row[] = [{ status: 'Open' }, { status: 'Open' }, { status: 'Addressed' }]

const meta = {
  title: 'Patterns/PanelFilter',
  component: PanelFilter,
  parameters: {
    docs: {
      description: {
        component:
          'Narrows a list inside a side panel: a small search box, the Filter menu as an icon, and the applied chips under them only once something is applied. One control per job: a panel whose tabs are already a segmented control never stacks a second segmented control for status; that status is a facet here. Leave out `search` for a short list. The list below it keeps its own empty and nothing-matches states.',
      },
    },
  },
  args: {},
} satisfies Meta<typeof PanelFilter<Row>>

export default meta
type Story = StoryObj<typeof meta>

function Demo({ withSearch }: { withSearch: boolean }) {
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  return (
    <div style={{ width: 360 }}>
      <PanelFilter<Row>
        search={
          withSearch ? { label: 'Search comments', value: term, onChange: setTerm } : undefined
        }
        filter={{
          label: 'Filter comments',
          facets: [{ key: 'status', label: 'Status', values: (r) => [r.status] }],
          rows,
          selection,
          onChange: setSelection,
        }}
      />
    </div>
  )
}

export const SearchAndFilter: Story = { render: () => <Demo withSearch /> }

export const FilterOnly: Story = { render: () => <Demo withSearch={false} /> }
