import { AppLink, IndexBody, TIER_LABEL, type Column, type IndexGroup } from '../../patterns'

import { accessHref, emptyMessage, stateOf, viaGroups, type Loaded } from './sections'
import type { EffectiveAccess, LibraryPreview, LibraryPreviewItem, ViaGroup } from './types'
import { pluralize } from '../../patterns/pluralize'

const SHOWN_UNSHARED = 12

interface PreviewRow {
  key: string
  kind: string
  label: string
  item: LibraryPreviewItem | null
  name: string
  href: string | null
  via: ViaGroup[]
}

function itemHref(kind: string, item: LibraryPreviewItem, userId: string): string | null {
  const back = `from=simulate&user=${encodeURIComponent(userId)}`
  if (kind === 'data_package') return `/admin/data-packages/${encodeURIComponent(item.id)}?${back}`
  if (kind === 'memory_domain')
    return `/admin/improvement/items?domain=${encodeURIComponent(item.id)}&${back}`
  return item.href ?? null
}

function deliverySub(kind: string, item: LibraryPreviewItem): string | undefined {
  if (!item.materialized) return undefined
  if (kind === 'data_package' || kind === 'memory_domain') return 'Downloads on their next pull'
  if (kind === 'marketplace_plugin') return 'Arrives with their next agnes update'
  return undefined
}

function stateWord(
  kind: string,
  item: LibraryPreviewItem,
  mode: string,
): { label: string; sub?: string } {
  const sub = deliverySub(kind, item)
  if (item.requirement === 'required')
    return { label: `${TIER_LABEL.required}, set by an admin`, sub }
  if (kind === 'marketplace_plugin')
    return item.in_stack
      ? { label: 'Added for them', sub }
      : { label: `${TIER_LABEL.available}, not added yet` }
  if (item.in_stack) return { label: 'In their Library', sub }
  if (mode === 'classic') return { label: 'Not in their Library until they add it' }
  return { label: `${TIER_LABEL.available}, no local copy yet` }
}

function previewColumns(mode: string): Column<PreviewRow>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      col: { width: '40%' },
      cell: (row) => (row.href ? <AppLink href={row.href}>{row.name}</AppLink> : row.name),
    },
    {
      id: 'via',
      header: 'Via',
      cell: (row) =>
        row.via.length === 0 ? (
          <span className="index-cell-muted">{row.item ? '—' : 'No group of theirs'}</span>
        ) : (
          row.via.map((via, index) => (
            <span key={via.group_id}>
              {index > 0 && ', '}
              <AppLink href={accessHref(via.kind === 'scope' ? undefined : via.group_id)}>
                {via.group_name}
              </AppLink>
            </span>
          ))
        ),
    },
    {
      id: 'state',
      header: 'In their Library',
      cell: (row) => {
        if (!row.item) return <span className="index-cell-muted">Not shared with them</span>
        const word = stateWord(row.kind, row.item, mode)
        return (
          <>
            {word.label}
            {word.sub && (
              <>
                <br />
                <span className="index-cell-muted">{word.sub}</span>
              </>
            )}
          </>
        )
      },
    },
  ]
}

export interface LibraryPreviewBodyProps {
  userId: string
  preview: Loaded<LibraryPreview>
  access: Loaded<EffectiveAccess>
  packages: Loaded<{ id: string; name: string }[]>
}

export function libraryPreviewMeta(preview: LibraryPreview | undefined): string | undefined {
  if (!preview) return undefined
  const count = preview.sections.reduce((n, section) => n + section.items.length, 0)
  return pluralize(count, 'item', 'items')
}

export function LibraryPreviewBody({ userId, preview, access, packages }: LibraryPreviewBodyProps) {
  const via = new Map(
    (access.data?.items ?? []).map((item) => [
      `${item.resource_type}:${item.resource_id}`,
      viaGroups(item),
    ]),
  )
  const rows: PreviewRow[] = (preview.data?.sections ?? []).flatMap((section) =>
    section.items.map((item) => ({
      key: `${section.kind}:${item.id}`,
      kind: section.kind,
      label: section.label,
      item,
      name: item.name,
      href: itemHref(section.kind, item, userId),
      via: via.get(`${section.kind}:${item.id}`) ?? [],
    })),
  )
  const isAdmin = access.data?.is_admin === true
  const reached = new Set([
    ...rows.filter((r) => r.kind === 'data_package').map((r) => r.item?.id),
    ...(access.data?.items ?? [])
      .filter((item) => item.resource_type === 'data_package')
      .map((item) => item.resource_id),
  ])
  const unshared = isAdmin ? [] : (packages.data ?? []).filter((p) => p.id && !reached.has(p.id))
  const unsharedRows: PreviewRow[] = unshared.slice(0, SHOWN_UNSHARED).map((p) => ({
    key: `unshared:${p.id}`,
    kind: 'unshared',
    label: 'Not shared with them',
    item: null,
    name: p.name,
    href: `/admin/data-packages/${encodeURIComponent(p.id)}?from=simulate&user=${encodeURIComponent(userId)}`,
    via: [],
  }))
  const all = [...rows, ...unsharedRows]
  const groups: IndexGroup<PreviewRow>[] = []
  for (const row of all) {
    let group = groups.find((g) => g.key === row.kind)
    if (!group) {
      group = {
        key: row.kind,
        label: row.label,
        hint:
          row.kind === 'unshared' && unshared.length > SHOWN_UNSHARED
            ? `+${unshared.length - SHOWN_UNSHARED} more not shared with them`
            : undefined,
        rows: [],
      }
      groups.push(group)
    }
    group.rows.push(row)
  }
  return (
    <>
      <p>
        What their Library lists, which of their groups brings each item, and whether it downloads.
      </p>
      {packages.isError && !isAdmin && (
        <p className="index-cell-muted">Could not load the packages not shared with them.</p>
      )}
      <IndexBody<PreviewRow>
        columns={previewColumns(preview.data?.mode ?? 'auto')}
        rows={all}
        rowKey={(row) => row.key}
        groups={groups}
        tableExtraClassName="data-table--stack"
        state={stateOf(preview, rows.length === 0 && unsharedRows.length === 0)}
        messages={{
          loading: 'Loading their Library',
          empty: emptyMessage(
            'Nothing shared yet',
            isAdmin
              ? 'nothing is granted to their groups. They still reach everything as an admin.'
              : 'nothing is granted to their groups.',
          ),
          failed: 'Could not load their Library.',
        }}
      />
    </>
  )
}
