import { Button, Checkbox, Label } from '@keboola/design'
import { useState } from 'react'
import { ListSearch, LongList, StateView, matchesAllTerms } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { RegistryTable } from './api'

const NOUN = { one: 'table', other: 'tables' }

export function tableMeta(table: RegistryTable): string {
  return [table.bucket, table.source_type, table.query_mode].filter(Boolean).join(' · ')
}

export interface TablePickerProps {
  open: boolean
  tables: RegistryTable[]
  chosen: string[]
  onAdd: (ids: string[]) => void
  onDismiss: () => void
}

export function TablePicker({ open, tables, chosen, onAdd, onDismiss }: TablePickerProps) {
  const [term, setTerm] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const available = tables.filter((table) => !chosen.includes(table.id))
  const close = () => {
    setPicked([])
    setTerm('')
    onDismiss()
  }
  const toggle = (id: string, on: boolean) =>
    setPicked((current) => (on ? [...current, id] : current.filter((item) => item !== id)))
  return (
    <DialogShell
      open={open}
      title="Add tables"
      onDismiss={close}
      actions={
        <>
          <Button variant="invisible" onClick={close}>
            Cancel
          </Button>
          <Button
            disabled={picked.length === 0}
            onClick={() => {
              onAdd(picked)
              close()
            }}
          >
            {picked.length > 1 ? `Add ${picked.length} tables` : 'Add table'}
          </Button>
        </>
      }
    >
      {available.length === 0 ? (
        <StateView
          state="empty"
          message={
            tables.length === 0
              ? 'No source to draw from yet. Register tables in Tables first.'
              : 'Every registered table is already in this package.'
          }
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {available.length > 6 && (
            <ListSearch count={available.length} noun={NOUN} value={term} onChange={setTerm} />
          )}
          <LongList
            rows={available}
            term={term}
            noun={NOUN}
            matches={(table, query) =>
              matchesAllTerms([table.name, table.id, tableMeta(table)].join(' '), query)
            }
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <StateView state="nothing_found" message="No table matches your search." />
              ) : (
                <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
                  {visible.map((table) => (
                    <li key={table.id} className="tw:flex tw:items-start tw:gap-2">
                      <Checkbox
                        id={`pick-${table.id}`}
                        checked={picked.includes(table.id)}
                        onCheckedChange={(checked) => toggle(table.id, checked === true)}
                      />
                      <Label htmlFor={`pick-${table.id}`} className="tw:flex tw:flex-col">
                        <span>{table.name}</span>
                        <span className="tw:text-xs tw:text-muted-foreground">
                          {tableMeta(table)}
                        </span>
                      </Label>
                    </li>
                  ))}
                </ul>
              )
            }
          </LongList>
        </div>
      )}
    </DialogShell>
  )
}
