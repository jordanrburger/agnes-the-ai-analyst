import { ResourcePicker } from '../../patterns/ResourcePicker'
import { tableLabel, tableMeta } from '../data-package-builder/TablePicker'
import type { RegistryTable } from '../data-package-builder/api'

const NOUN = { one: 'table', other: 'tables' }

export interface DatasetTablePickerProps {
  dataset: string | null
  tables: RegistryTable[]
  loadFailed?: boolean
  onLink: (tableId: string) => Promise<void>
  onDismiss: () => void
}

export function DatasetTablePicker({
  dataset,
  tables,
  loadFailed = false,
  onLink,
  onDismiss,
}: DatasetTablePickerProps) {
  return (
    <ResourcePicker
      open={dataset !== null}
      title={dataset ? `Link “${dataset}” to a table` : 'Link a table'}
      noun={NOUN}
      kinds={[
        {
          key: 'table',
          label: 'Tables',
          glyph: 'table',
          items: tables
            .filter((table) => table.source_type !== 'internal')
            .map((table) => ({
              id: table.id,
              kind: 'table',
              name: tableLabel(table),
              meta: tableMeta(table),
              keywords: `${table.name} ${table.id}`,
            })),
        },
      ]}
      single
      empty={
        loadFailed
          ? 'The tables could not be loaded. Close this window and open it again to retry.'
          : 'No registered tables yet. Register the table in Admin → Tables first.'
      }
      submitLabel={() => 'Link table'}
      onSubmit={async (picked) => {
        const [only] = picked
        if (picked.length !== 1 || !only) throw new Error('Choose one table.')
        await onLink(only.id)
      }}
      onDismiss={onDismiss}
    />
  )
}
