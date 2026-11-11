import { useContext, type MouseEvent, type ReactNode } from 'react'
import {
  IndexLayoutContext,
  TagChip,
  Timestamp,
  type Column,
  type StatusTone,
} from '../../patterns'
import { KnowledgeStatus } from './KnowledgeStatus'

export interface ColumnMark {
  tone: StatusTone
  label: string
}

const NOT_SET = '—'

export const WIDTH = { kind: '140px', status: '200px', person: '160px', updated: '110px' } as const

export const HIDE_BELOW = { kind: 860, person: 1000, updated: 700, status: 600 } as const

export function StackedStatus({ mark, kind }: { mark: ColumnMark | null; kind?: string }) {
  const layout = useContext(IndexLayoutContext)
  if (!(layout.width > 0 && layout.width < HIDE_BELOW.status)) return null
  if (!mark && !kind) return null
  return (
    <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:pt-1">
      {kind ? <TagChip>{kind}</TagChip> : null}
      {mark ? <KnowledgeStatus tone={mark.tone} label={mark.label} /> : null}
    </span>
  )
}

export function openOnPlainClick<T>(row: T, onOpen: (row: T) => void) {
  return {
    onClick: (event: MouseEvent<HTMLAnchorElement>) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
      event.preventDefault()
      onOpen(row)
    },
  }
}

export function textColumn<T>(
  id: string,
  header: string,
  text: (row: T) => string | null | undefined,
  width: string,
  hideBelow?: number,
): Column<T> {
  return {
    id,
    header,
    hideBelow,
    col: { width },
    cell: (row) => {
      const value = text(row)
      return (
        <span className="tw:block tw:truncate tw:text-sm" title={value ?? undefined}>
          {value || NOT_SET}
        </span>
      )
    },
  }
}

export function statusColumn<T>(
  mark: (row: T) => ColumnMark | null,
  fallback: ColumnMark | null,
  width: string = WIDTH.status,
): Column<T> {
  return {
    id: 'status',
    header: 'Status',
    hideBelow: HIDE_BELOW.status,
    col: { width },
    cell: (row) => {
      const shown = mark(row) ?? fallback
      return shown ? <KnowledgeStatus tone={shown.tone} label={shown.label} /> : NOT_SET
    },
  }
}

export function kindColumn<T>(label: (row: T) => string, hideBelow?: number): Column<T> {
  return {
    id: 'kind',
    header: 'Kind',
    hideBelow,
    col: { width: WIDTH.kind },
    cell: (row) => <TagChip>{label(row)}</TagChip>,
  }
}

export function updatedColumn<T>(value: (row: T) => string | null | undefined): Column<T> {
  return {
    id: 'updated',
    header: 'Updated',
    headClassName: 'tw:text-right',
    hideBelow: HIDE_BELOW.updated,
    col: { width: WIDTH.updated },
    cell: (row): ReactNode => {
      const at = value(row)
      return (
        <span className="tw:block tw:whitespace-nowrap tw:text-right tw:text-sm">
          {at ? <Timestamp value={at} mode="relative" /> : NOT_SET}
        </span>
      )
    },
  }
}

const PANEL_COLUMNS = new Set(['name', 'status'])

export function withPanel<T>(columns: Column<T>[], panelOpen: boolean): Column<T>[] {
  return panelOpen ? columns.filter((column) => PANEL_COLUMNS.has(column.id)) : columns
}
