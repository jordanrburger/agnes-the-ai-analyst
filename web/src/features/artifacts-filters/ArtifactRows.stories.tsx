import type { Meta, StoryObj } from '@storybook/react-vite'
import { useLayoutEffect } from 'react'
import { IndexBody } from '../../patterns'
import { ArtifactCard, columns, type RowContext } from './columns'
import type { ArtifactRowData } from './types'

const noop = () => undefined

const row = (id: string, title: string, topics: string[], labels: string[]): ArtifactRowData =>
  ({
    id,
    title,
    status: 'final',
    owner_user_id: 'u-me',
    owner_name: 'Ada Lovelace',
    access_label: 'only_owner',
    created_at: '2026-10-15T18:24:00Z',
    updated_at: '2026-10-22T16:27:00Z',
    opens_total: 4,
    opens_unique: 1,
    all_topics: topics,
    my_tags: labels,
    capabilities: { edit: true, share: true, ask_agnes: false, public_links: true },
  }) as ArtifactRowData

const ROWS = [
  row(
    'a1',
    'Quarterly revenue review for the finance and operations teams',
    ['quarterly-review', 'finance', 'operations', 'revenue', 'planning', 'board', 'forecast'],
    ['finance-operations', 'board-pack', 'q4'],
  ),
  row(
    'a2',
    'Churn analysis',
    ['customer-retention-analysis', 'churn', 'cohorts', 'subscriptions'],
    ['customer-success-team', 'retention'],
  ),
  row('a3', 'Pipeline runbook', ['runbook', 'pipelines'], ['data-platform-on-call', 'ops']),
  row('a4', 'Untagged page', [], []),
]

const ctx = (kinds: boolean, look: boolean): RowContext => ({
  me: 'u-me',
  activeTopics: ['finance'],
  activeTags: ['retention'],
  onTopic: noop,
  checked: new Set(),
  onCheck: noop,
  detailsHref: (r) => `#${r.id}`,
  onWatch: noop,
  onCopyLink: noop,
  onSetStatus: noop,
  onTrash: noop,
  onRestore: noop,
  kinds,
  look,
})

function Rows({
  width,
  kinds,
  look,
  view,
}: {
  width: number
  kinds: boolean
  look: boolean
  view: 'table' | 'cards'
}) {
  const compact = width < 1100
  useLayoutEffect(() => {
    const root = document.documentElement
    if (!look) return
    root.dataset.look = 'next'
    return () => {
      delete root.dataset.look
    }
  }, [look])
  const context = ctx(kinds, look)
  return (
    <div style={{ width }}>
      <IndexBody<ArtifactRowData>
        columns={columns(context, compact)}
        rows={ROWS}
        rowKey={(r) => r.id}
        state="ready"
        messages={{ loading: 'Loading artifacts…', empty: 'No artifacts' }}
        view={view}
        tableExtraClassName={look ? 'data-table--fixed' : undefined}
        card={(r) => <ArtifactCard row={r} ctx={context} />}
      />
    </div>
  )
}

const meta = {
  title: 'Artifacts/Rows with many tags',
  component: Rows,
  args: { width: 1340, kinds: false, look: false, view: 'table' },
} satisfies Meta<typeof Rows>

export default meta
type Story = StoryObj<typeof meta>

export const Table: Story = {}

export const TableWithKinds: Story = { args: { kinds: true, look: true } }

export const NarrowTable: Story = { args: { width: 1000 } }

export const NarrowTableWithKinds: Story = { args: { width: 1000, kinds: true, look: true } }

export const NarrowestTable: Story = { args: { width: 800 } }

export const NarrowestTableWithKinds: Story = { args: { width: 800, kinds: true, look: true } }

export const Cards: Story = { args: { width: 900, view: 'cards' } }
