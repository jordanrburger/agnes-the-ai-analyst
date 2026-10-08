import { Button, ButtonInline, Popover, Select, type SelectItem } from '@keboola/design'
import { SlidersHorizontal } from '@keboola/design/icons'
import { useState } from 'react'
import { GROUP_BY_LABEL, SORT_LABEL, type GroupBy, type SortBy } from './requests'

export interface RequestDisplayPrefs {
  group: GroupBy
  sort: SortBy
}

export const DEFAULT_DISPLAY: RequestDisplayPrefs = { group: 'severity', sort: 'oldest' }

const STORAGE_KEY = 'agnes.admin-agent-requests.display'

const GROUPS = Object.keys(GROUP_BY_LABEL) as GroupBy[]
const SORTS = Object.keys(SORT_LABEL) as SortBy[]

export function parseDisplay(value: unknown): RequestDisplayPrefs {
  if (!value || typeof value !== 'object') return DEFAULT_DISPLAY
  const { group, sort } = value as { group?: unknown; sort?: unknown }
  return {
    group: GROUPS.find((g) => g === group) ?? DEFAULT_DISPLAY.group,
    sort: SORTS.find((s) => s === sort) ?? DEFAULT_DISPLAY.sort,
  }
}

function readDisplay(): RequestDisplayPrefs {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    return raw ? parseDisplay(JSON.parse(raw)) : DEFAULT_DISPLAY
  } catch {
    return DEFAULT_DISPLAY
  }
}

function writeDisplay(prefs: RequestDisplayPrefs) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs))
  } catch {
    return
  }
}

/** Group by and sort, remembered in this browser. */
export function useRequestDisplay(): [RequestDisplayPrefs, (next: RequestDisplayPrefs) => void] {
  const [prefs, setPrefs] = useState(readDisplay)
  return [
    prefs,
    (next) => {
      setPrefs(next)
      writeDisplay(next)
    },
  ]
}

const GROUP_ITEMS: SelectItem[] = GROUPS.map((value) => ({ value, label: GROUP_BY_LABEL[value] }))
const SORT_ITEMS: SelectItem[] = SORTS.map((value) => ({ value, label: SORT_LABEL[value] }))

/** The toolbar's Display menu, next to Filter: how the waiting requests are grouped and ordered. */
export function RequestDisplay({
  prefs,
  onChange,
}: {
  prefs: RequestDisplayPrefs
  onChange: (next: RequestDisplayPrefs) => void
}) {
  const changed = prefs.group !== DEFAULT_DISPLAY.group || prefs.sort !== DEFAULT_DISPLAY.sort
  return (
    <Popover>
      <Popover.Trigger asChild>
        <Button type="button" variant="invisible" size="small">
          <SlidersHorizontal aria-hidden size={16} />
          Display
          {changed && <span className="tw:sr-only">(changed)</span>}
          {changed && <span aria-hidden className="rq-changed" />}
        </Button>
      </Popover.Trigger>
      <Popover.Content align="end" collisionPadding={16} className="tw:w-72 tw:p-4">
        <div className="tw:flex tw:flex-col tw:gap-4">
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id="rq-display-group" className="tw:text-sm">
              Group by
            </span>
            <span className="tw:w-40">
              <Select
                aria-labelledby="rq-display-group"
                sizing="small"
                items={GROUP_ITEMS}
                value={prefs.group}
                onValueChange={(next) => {
                  const group = GROUPS.find((g) => g === next)
                  if (group) onChange({ ...prefs, group })
                }}
              />
            </span>
          </div>
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id="rq-display-sort" className="tw:text-sm">
              Sort
            </span>
            <span className="tw:w-40">
              <Select
                aria-labelledby="rq-display-sort"
                sizing="small"
                items={SORT_ITEMS}
                value={prefs.sort}
                onValueChange={(next) => {
                  const sort = SORTS.find((s) => s === next)
                  if (sort) onChange({ ...prefs, sort })
                }}
              />
            </span>
          </div>
          <span>
            <ButtonInline disabled={!changed} onClick={() => onChange(DEFAULT_DISPLAY)}>
              Reset to default
            </ButtonInline>
          </span>
        </div>
      </Popover.Content>
    </Popover>
  )
}
