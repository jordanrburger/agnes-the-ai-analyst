import { RelatedList, ResourceName, type Column, type IndexGroup } from '../../patterns'
import { groupHref, kindGlyph, reachText, type ResourceRow } from './model'

export const RESOURCE_COLUMNS: Column<ResourceRow>[] = [
  {
    id: 'name',
    header: 'Name',
    col: { width: '60%' },
    cell: (row) => (
      <ResourceName
        kind={kindGlyph(row.type)}
        title={row.name}
        meta={[row.owner ? `owned by ${row.owner}` : null, row.description || null]
          .filter(Boolean)
          .join(' · ')}
      />
    ),
  },
  {
    id: 'holders',
    header: 'Who has it',
    col: { width: '40%' },
    compact: 'hide',
    cell: (row) =>
      row.holders.length === 0 ? (
        <span className="index-cell-muted">{reachText(row)}</span>
      ) : (
        <RelatedList
          label={`Who has ${row.name}`}
          variant="chips"
          limit={3}
          items={row.holders.map((holder) => ({
            href: groupHref(holder.grant.group_id),
            label: holder.name,
            kind: 'group',
          }))}
        />
      ),
  },
]

export function kindGroups(rows: ResourceRow[]): IndexGroup<ResourceRow>[] {
  const groups = new Map<string, IndexGroup<ResourceRow>>()
  for (const row of rows) {
    const group = groups.get(row.type) ?? {
      key: row.type,
      label: row.typeDisplay,
      hint: row.typeDescription || undefined,
      rows: [],
    }
    group.rows.push(row)
    groups.set(row.type, group)
  }
  return [...groups.values()]
}
