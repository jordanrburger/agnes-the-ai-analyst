import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { ResourcePicker, type PickerItem } from '../../patterns'
import { OrgChartChip } from '../../patterns/OrgChart'
import { pluralize } from '../../patterns/pluralize'
import type { PickerSearchPage } from '../../patterns/ResourcePicker'
import { groupKey, peopleApi } from './api'
import { GROUP_ORIGIN_LABELS } from './model'

const PAGE = 25

export function GroupLensPicker({
  value,
  onChange,
}: {
  value?: string
  onChange: (id: string | undefined) => void
}) {
  const [open, setOpen] = useState(false)
  const cursors = useRef(new Map<string, string>())
  const named = useQuery({
    queryKey: groupKey(value ?? '', { limit: 1 }),
    queryFn: () => peopleApi.group(value ?? '', { limit: 1 }),
    enabled: Boolean(value),
  })

  const search = async (term: string, offset = 0): Promise<PickerSearchPage> => {
    const cursor = offset > 0 ? (cursors.current.get(`${term}:${offset}`) ?? null) : null
    const page = await peopleApi.groups({ q: term, limit: PAGE, cursor })
    const next = offset + page.data.length
    if (page.has_more && page.next_cursor) cursors.current.set(`${term}:${next}`, page.next_cursor)
    return {
      items: page.data.map((row): PickerItem => ({
        id: row.id,
        kind: 'group',
        name: row.label,
        meta: `${GROUP_ORIGIN_LABELS[row.origin]} · ${pluralize(row.member_count, 'member', 'members')}`,
      })),
      nextOffset: page.has_more && page.next_cursor ? next : null,
      total: page.total,
    }
  }

  return (
    <>
      {value ? (
        <>
          <OrgChartChip
            label={`Group: ${named.data?.label ?? '…'}`}
            clearLabel="Clear the group"
            onClear={() => onChange(undefined)}
          />
          <Button variant="invisible" size="small" onClick={() => setOpen(true)}>
            Change group
          </Button>
        </>
      ) : (
        <Button variant="invisible" size="small" onClick={() => setOpen(true)}>
          Choose a group…
        </Button>
      )}
      <ResourcePicker
        open={open}
        single
        title="Choose a group"
        source="people-groups"
        noun={{ one: 'group', other: 'groups' }}
        kinds={[{ key: 'group', label: 'Groups', glyph: 'group', search }]}
        submitLabel={() => 'Show its members'}
        onSubmit={(chosen) => {
          const picked = chosen[0]
          if (picked) onChange(picked.id)
          setOpen(false)
        }}
        onDismiss={() => setOpen(false)}
      />
    </>
  )
}
