import { ToggleGroup } from '@keboola/design'
import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { ResourcePicker, type PickerKind } from './ResourcePicker'

const tables = Array.from({ length: 14 }, (_, i) => ({
  id: `t${i}`,
  kind: 'table',
  name:
    ['Orders', 'Leads', 'Invoices', 'Sessions', 'Accounts', 'Contracts', 'Tickets'][i % 7] +
    (i > 6 ? ' (archive)' : ''),
  meta: i % 2 ? 'Keboola · out.c-sales' : 'BigQuery · analytics',
}))

const KINDS: PickerKind[] = [
  {
    key: 'data_package',
    label: 'Data packages',
    glyph: 'data',
    items: [
      { id: 'p1', kind: 'data_package', name: 'Sales core', meta: '12 tables' },
      { id: 'p2', kind: 'data_package', name: 'Support', meta: '4 tables' },
    ],
  },
  { key: 'table', label: 'Tables', glyph: 'table', items: tables },
  {
    key: 'skill',
    label: 'Skills',
    glyph: 'skill',
    items: [
      { id: 's1', kind: 'skill', name: 'SQL helper' },
      { id: 's2', kind: 'skill', name: 'Churn analysis' },
    ],
  },
  {
    key: 'corpus_file',
    label: 'Files',
    glyph: 'doc',
    search: (term) =>
      new Promise((resolve) =>
        setTimeout(
          () =>
            resolve(
              ['Q3 plan.pdf', 'Pricing 2026.xlsx', 'Onboarding guide.docx']
                .filter((name) => name.toLowerCase().includes(term.toLowerCase()))
                .map((name, i) => ({
                  id: `f${i}`,
                  kind: 'corpus_file',
                  name,
                  meta: 'SharePoint · Sales',
                })),
            ),
          400,
        ),
      ),
  },
]

const meta = {
  title: 'Patterns/ResourcePicker',
  component: ResourcePicker,
  args: {
    open: true,
    title: 'Grant access to Finance',
    kinds: KINDS,
    submitLabel: (n: number) => (n > 1 ? `Grant ${n}` : 'Grant access'),
    onSubmit: () => new Promise<void>((resolve) => setTimeout(resolve, 600)),
    onDismiss: () => {},
  },
} satisfies Meta<typeof ResourcePicker>

export default meta
type Story = StoryObj<typeof meta>

function TierFooter() {
  const [tier, setTier] = useState('available')
  return (
    <ToggleGroup type="single" value={tier} onValueChange={(next) => next && setTier(next)}>
      <ToggleGroup.Item value="available">Optional</ToggleGroup.Item>
      <ToggleGroup.Item value="required">Automatic</ToggleGroup.Item>
    </ToggleGroup>
  )
}

export const GrantAcrossKinds: Story = {
  args: {
    unavailable: (item) => (item.id === 'p2' ? 'Already granted' : null),
    held: (item) => item.id === 'p2',
    footer: <TierFooter />,
  },
}

export const OneKind: Story = {
  args: {
    title: 'Add tables',
    noun: { one: 'table', other: 'tables' },
    kinds: [KINDS[1]!],
    submitLabel: (n: number) => (n > 1 ? `Add ${n} tables` : 'Add table'),
  },
}

export const ChooseOne: Story = {
  args: {
    title: 'Link “Orders” to a table',
    noun: { one: 'table', other: 'tables' },
    kinds: [KINDS[1]!],
    single: true,
    submitLabel: () => 'Link table',
  },
}

export const NothingToChoose: Story = {
  args: { kinds: [], empty: 'No source to draw from yet. Register tables in Tables first.' },
}

export const SaveFails: Story = {
  args: { onSubmit: () => Promise.reject(new Error('Finance already holds Sales core.')) },
}

export const PagedServerSearch: Story = {
  args: {
    title: 'Add documents to collection',
    noun: { one: 'document', other: 'documents' },
    kinds: [
      {
        key: 'artifact',
        label: 'Artifacts',
        glyph: 'doc',
        search: async (term, offset = 0) => {
          const matches = Array.from({ length: 60 }, (_, index) => ({
            id: `policy-${index}`,
            kind: 'artifact',
            name: `Company policy ${index + 1}`,
          })).filter((item) => item.name.toLowerCase().includes(term.toLowerCase()))
          return {
            items: matches.slice(offset, offset + 25),
            total: matches.length,
            nextOffset: offset + 25 < matches.length ? offset + 25 : null,
          }
        },
      },
    ],
    submitLabel: (count: number) => `Add ${count} documents`,
  },
}
