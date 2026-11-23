import {
  BrainIcon,
  ClockIcon,
  CpuIcon,
  GaugeIcon,
  LightbulbIcon,
  Link2Icon,
  LockIcon,
  HandIcon,
  SlidersHorizontalIcon,
} from '@keboola/design/icons'
import type { ReactNode } from 'react'
import { ChangeRow } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { ChangeValue } from './ChangeValue'
import type { SettingRow } from './api'
import { TextChange } from './TextChange'
import { isLongText } from './textPieces'

const ICONS: Readonly<Record<string, ReactNode>> = {
  model: <CpuIcon />,
  runtime: <CpuIcon />,
  token_budget_monthly: <GaugeIcon />,
  knowledge: <BrainIcon />,
  memory_mode: <BrainIcon />,
  memory_write_mode: <BrainIcon />,
  instructions: <LightbulbIcon />,
  priorities: <LightbulbIcon />,
  schedules: <ClockIcon />,
  connections: <Link2Icon />,
  plugins: <Link2Icon />,
  sign_in_modes: <LockIcon />,
  action_policy: <LockIcon />,
  check_before: <HandIcon />,
}

const iconFor = (field: string): ReactNode =>
  ICONS[field.split('.')[0] ?? field] ?? <SlidersHorizontalIcon />

const listText = (items: readonly string[] | null | undefined) =>
  items && items.length > 0 ? items.join(', ') : ''

const shortValue = (value: unknown): string => {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? 'On' : 'Off'
  if (typeof value === 'number') return formatNumber(value)
  return typeof value === 'string' ? value : JSON.stringify(value)
}

const share = (before: unknown, after: unknown) => {
  if (typeof before !== 'number' || typeof after !== 'number') return undefined
  const top = Math.max(before, after)
  return top > 0 ? { before: before / top, after: after / top } : undefined
}

function ListChange({ row }: { row: SettingRow }) {
  const added = listText(row.added)
  const removed = listText(row.removed)
  return (
    <ChangeRow
      icon={iconFor(row.field)}
      label={row.label}
      before={removed ? `− ${removed}` : added ? '—' : 'Same items'}
      after={added ? `+ ${added}` : removed ? '—' : 'New order'}
    />
  )
}

export function ChangeRows({ rows }: { rows: readonly SettingRow[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {rows.map((row) =>
        row.added || row.removed ? (
          <ListChange key={row.field} row={row} />
        ) : isLongText(row.before, row.after) ? (
          <TextChange
            key={row.field}
            label={row.label}
            before={String(row.before)}
            after={String(row.after)}
          />
        ) : [row.before, row.after].some((value) => typeof value === 'object' && value !== null) ? (
          <p key={row.field} className="tw:m-0 tw:text-sm tw:whitespace-pre-wrap">
            <span className="tw:font-semibold">{row.label}: </span>
            <ChangeValue value={row.before} struck />
            <span aria-hidden> → </span>
            <span className="tw:sr-only"> becomes </span>
            <ChangeValue value={row.after} />
          </p>
        ) : (
          <ChangeRow
            key={row.field}
            icon={iconFor(row.field)}
            label={row.label}
            before={shortValue(row.before)}
            after={shortValue(row.after)}
            share={share(row.before, row.after)}
          />
        ),
      )}
    </div>
  )
}
