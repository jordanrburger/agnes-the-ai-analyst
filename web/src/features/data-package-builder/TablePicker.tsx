import { ResourcePicker } from '../../patterns/ResourcePicker'
import type { RegistryTable } from './api'

const NOUN = { one: 'table', other: 'tables' }

export function tableLabel(table: RegistryTable): string {
  return table.display_name || table.name
}

export function tableMeta(table: RegistryTable): string {
  const id = tableLabel(table) === table.name ? null : table.id
  return [id, table.bucket, table.source_type, table.query_mode].filter(Boolean).join(' · ')
}

export interface TablePickerProps {
  open: boolean
  tables: RegistryTable[]
  chosen: string[]
  onAdd: (ids: string[]) => void
  onDismiss: () => void
}

export function TablePicker({ open, tables, chosen, onAdd, onDismiss }: TablePickerProps) {
  return (
    <ResourcePicker
      open={open}
      title="Add tables"
      noun={NOUN}
      kinds={[
        {
          key: 'table',
          label: 'Tables',
          glyph: 'table',
          items: tables.map((table) => ({
            id: table.id,
            kind: 'table',
            name: tableLabel(table),
            meta: tableMeta(table),
            keywords: `${table.name} ${table.id}`,
          })),
        },
      ]}
      unavailable={(item) => (chosen.includes(item.id) ? 'Already in this package' : null)}
      empty="No source to draw from yet. Register tables in Tables first."
      submitLabel={(n) => (n > 1 ? `Add ${n} tables` : 'Add table')}
      onSubmit={(picked) => onAdd(picked.map((item) => item.id))}
      onDismiss={onDismiss}
    />
  )
}
