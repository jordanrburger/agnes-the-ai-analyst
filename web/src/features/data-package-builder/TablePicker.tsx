import { ButtonInline } from '@keboola/design'
import { AppLink } from '../../patterns'
import { ResourcePicker } from '../../patterns/ResourcePicker'
import { CONNECT_HREF, REGISTER_HREF } from './storedDraft'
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
  onLeave?: (href: string) => void
}

function NotHere({ onLeave }: { onLeave?: (href: string) => void }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
      <p className="tw:m-0 tw:font-medium">Can’t find the table you need?</p>
      <p className="tw:m-0 tw:text-muted-foreground">
        {onLeave ? (
          <ButtonInline color="link" onClick={() => onLeave(REGISTER_HREF)}>
            Register a table
          </ButtonInline>
        ) : (
          <ButtonInline asChild color="link">
            <AppLink href={REGISTER_HREF}>Register a table</AppLink>
          </ButtonInline>
        )}{' '}
        — it is in a source you have already connected, but nothing has cataloged it yet.
      </p>
      {onLeave && (
        <p className="tw:m-0 tw:text-muted-foreground">
          <ButtonInline color="link" onClick={() => onLeave(CONNECT_HREF)}>
            Connect a source
          </ButtonInline>{' '}
          — its warehouse or project is not connected at all.
        </p>
      )}
      {onLeave && (
        <p className="tw:m-0 tw:text-muted-foreground">Your draft is kept while you do either.</p>
      )}
    </div>
  )
}

export function TablePicker({ open, tables, chosen, onAdd, onDismiss, onLeave }: TablePickerProps) {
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
      held={(item) => chosen.includes(item.id)}
      empty="No source to draw from yet. Register tables in Tables first."
      submitLabel={(n) => (n > 1 ? `Add ${n} tables` : 'Add table')}
      onSubmit={(picked) => onAdd(picked.map((item) => item.id))}
      onDismiss={onDismiss}
      footer={<NotHere onLeave={onLeave} />}
    />
  )
}
