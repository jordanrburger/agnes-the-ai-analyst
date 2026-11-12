import { Button } from '@keboola/design'
import { buildGroups, type IndexGrouping } from '../../patterns'
import { GROUP_KIND, tabOfSection } from './state'
import type { Entry, ViewId } from './types'

export const ROWS_PER_SECTION = 5

export function cappedGroupings(
  groupings: readonly IndexGrouping<Entry>[],
  onSeeAll: (view: ViewId) => void,
  keep: readonly (string | null | undefined)[] = [],
): IndexGrouping<Entry>[] {
  return groupings.map((grouping) =>
    grouping.id !== GROUP_KIND
      ? grouping
      : {
          ...grouping,
          build: (rows) =>
            buildGroups(rows, { ...grouping, build: undefined })?.map((group) => {
              const view = group.rows[0] ? tabOfSection(group.rows[0].section.key) : undefined
              if (!view || group.rows.length <= ROWS_PER_SECTION) return group
              return {
                ...group,
                rows: capRows(group.rows, keep),
                countLabel: String(group.rows.length),
                end: (
                  <>
                    {group.end}
                    <Button
                      type="button"
                      variant="invisible"
                      size="small"
                      aria-label={`See all ${group.rows.length} ${group.label}`}
                      onClick={() => onSeeAll(view)}
                    >
                      See all {group.rows.length}
                    </Button>
                  </>
                ),
              }
            }),
        },
  )
}

function capRows(rows: readonly Entry[], keep: readonly (string | null | undefined)[]): Entry[] {
  const head = rows.slice(0, ROWS_PER_SECTION)
  const pinned = rows.slice(ROWS_PER_SECTION).filter((row) => keep.includes(row.key))
  if (pinned.length === 0) return head
  return [...head.slice(0, Math.max(0, ROWS_PER_SECTION - pinned.length)), ...pinned]
}
