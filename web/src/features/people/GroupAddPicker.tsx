import { useRef } from 'react'
import { ResourcePicker, type PickerItem } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { PickerSearchPage } from '../../patterns/ResourcePicker'
import { peopleApi } from './api'
import { GROUP_ORIGIN_LABELS } from './model'

const PAGE = 25

export function GroupAddPicker({
  open,
  taken,
  onPick,
  onDismiss,
}: {
  open: boolean
  taken: readonly string[]
  onPick: (id: string, label: string) => void
  onDismiss: () => void
}) {
  const cursors = useRef(new Map<string, string>())

  const search = async (term: string, offset = 0): Promise<PickerSearchPage> => {
    const cursor = offset > 0 ? (cursors.current.get(`${term}:${offset}`) ?? null) : null
    const page = await peopleApi.groups({ q: term, limit: PAGE, cursor })
    const next = offset + page.data.length
    if (page.has_more && page.next_cursor) cursors.current.set(`${term}:${next}`, page.next_cursor)
    return {
      items: page.data
        .filter((row) => !taken.includes(row.id))
        .map((row): PickerItem => ({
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
    <ResourcePicker
      open={open}
      single
      title="Add a group"
      source="people-groups"
      noun={{ one: 'group', other: 'groups' }}
      kinds={[{ key: 'group', label: 'Groups', glyph: 'group', search }]}
      submitLabel={() => 'Colour this group'}
      onSubmit={(chosen) => {
        const picked = chosen[0]
        if (picked) onPick(picked.id, picked.name)
        onDismiss()
      }}
      onDismiss={onDismiss}
    />
  )
}
