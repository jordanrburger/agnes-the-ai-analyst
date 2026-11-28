import { Button } from '@keboola/design'
import { IndexBody, LoadFailed, StateView } from '../../patterns'
import {
  ContentSystemCard,
  contentSystemKey,
  contentSystemSel,
  isStyle,
  type ContentSystemRow,
} from './ContentSystems'
import {
  DesignSystemCard,
  designSystemKey,
  designSystemSel,
  useDesignSystemFonts,
  type DesignSystemRow,
} from './DesignSystems'

export type SystemRow =
  | { kind: 'design'; row: DesignSystemRow }
  | { kind: 'content'; row: ContentSystemRow }

export type SystemSelection = SystemRow | undefined

interface SystemsQuery {
  isPending: boolean
  isError: boolean
  error: unknown
  refetch: () => unknown
}

export function systemSel(item: SystemRow): string {
  return item.kind === 'design' ? designSystemSel(item.row) : contentSystemSel(item.row)
}

export function unlistedDesignSystemRef(
  sel: string | undefined,
  design: DesignSystemRow[],
): string | undefined {
  const [prefix, ...rest] = sel?.split(':') ?? []
  const key = rest.join(':')
  if (prefix !== 'design' || !key) return undefined
  return design.some((row) => designSystemKey(row) === key) ? undefined : key
}

export function findSystem(
  sel: string | undefined,
  design: DesignSystemRow[],
  content: ContentSystemRow[],
): SystemSelection {
  if (!sel) return undefined
  const [prefix, ...rest] = sel.split(':')
  const kind = prefix === 'design' || prefix === 'content' ? prefix : undefined
  const key = kind ? rest.join(':') : sel
  const designRow =
    kind !== 'content' ? design.find((row) => designSystemKey(row) === key) : undefined
  if (designRow) return { kind: 'design', row: designRow }
  const contentRow =
    kind !== 'design' ? content.find((row) => contentSystemKey(row) === key) : undefined
  return contentRow ? { kind: 'content', row: contentRow } : undefined
}

export function SystemsList({
  design,
  content,
  designQuery,
  contentQuery,
  searching,
  canAddStarters,
  selected,
  onSelect,
  onNewDesignSystem,
  onClearSearch,
}: {
  design: DesignSystemRow[]
  content: ContentSystemRow[]
  designQuery: SystemsQuery
  contentQuery: SystemsQuery
  searching: boolean
  canAddStarters: boolean
  selected: SystemSelection
  onSelect: (item: SystemRow) => void
  onNewDesignSystem: () => void
  onClearSearch: () => void
}) {
  useDesignSystemFonts(design.flatMap((row) => row.font_links ?? []))
  if (designQuery.isPending && contentQuery.isPending)
    return <StateView state="loading" message="Loading systems…" />
  if (designQuery.isError && contentQuery.isError)
    return (
      <LoadFailed
        what="the systems"
        query={{
          error: designQuery.error,
          refetch: () => Promise.all([designQuery.refetch(), contentQuery.refetch()]),
        }}
      />
    )
  const designReady = !designQuery.isPending && !designQuery.isError
  const bothReady = designReady && !contentQuery.isPending && !contentQuery.isError
  if (bothReady && searching && design.length === 0 && content.length === 0)
    return (
      <StateView
        state="nothing_found"
        message="No system matches this search."
        action={
          <Button type="button" variant="secondary" size="small" onClick={onClearSearch}>
            Clear search
          </Button>
        }
      />
    )
  const designRows: SystemRow[] = design.map((row) => ({ kind: 'design', row }))
  const structureRows: SystemRow[] = content
    .filter((row) => !isStyle(row))
    .map((row) => ({ kind: 'content', row }))
  const styleRows: SystemRow[] = content.filter(isStyle).map((row) => ({ kind: 'content', row }))
  const groups = [
    { key: 'design', label: 'Design systems', rows: designRows },
    { key: 'structure', label: 'Document types', rows: structureRows },
    { key: 'style', label: 'Writing styles', rows: styleRows },
  ].filter((group) => group.rows.length > 0)
  const selectedKey = selected ? systemSel(selected) : null
  return (
    <>
      {designQuery.isError ? (
        <LoadFailed what="the design systems" query={designQuery} />
      ) : designReady && !searching && design.length === 0 ? (
        <StateView
          state="empty"
          message={
            canAddStarters
              ? 'No design systems yet. Add the starter design systems, or create one and publish its first version with agnes design-system version.'
              : 'No design systems yet. Create one, then publish its first version with agnes design-system version.'
          }
          action={
            <Button type="button" variant="secondary" size="small" onClick={onNewDesignSystem}>
              New design system
            </Button>
          }
        />
      ) : null}
      {contentQuery.isError ? <LoadFailed what="the content systems" query={contentQuery} /> : null}
      {groups.length > 0 ? (
        <IndexBody<SystemRow>
          view="cards"
          columns={[]}
          rows={[...designRows, ...structureRows, ...styleRows]}
          rowKey={systemSel}
          state="ready"
          messages={{ loading: 'Loading systems…', empty: null }}
          selectedKey={selectedKey}
          onRowActivate={onSelect}
          card={(item) =>
            item.kind === 'design' ? (
              <DesignSystemCard
                row={item.row}
                selected={selectedKey === systemSel(item)}
                onSelect={() => onSelect(item)}
              />
            ) : (
              <ContentSystemCard
                row={item.row}
                selected={selectedKey === systemSel(item)}
                onSelect={() => onSelect(item)}
              />
            )
          }
          groups={groups}
        />
      ) : null}
    </>
  )
}
