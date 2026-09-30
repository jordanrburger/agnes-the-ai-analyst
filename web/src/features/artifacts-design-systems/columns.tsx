import type { Column } from '../../patterns'
import type { DesignSystem } from './types'

export function matchesFilter(row: DesignSystem, term: string): boolean {
  const needle = term.toLowerCase()
  return (
    (row.name ?? '').toLowerCase().includes(needle) ||
    (row.slug ?? '').toLowerCase().includes(needle) ||
    (row.description ?? '').toLowerCase().includes(needle)
  )
}

export function DesignSystemBadges({ row }: { row: DesignSystem }) {
  return (
    <div className="dsg-card__badges">
      {row.head_version ? (
        <span className="badge badge--success">v{row.head_version}</span>
      ) : (
        <span className="badge badge--warn">no version yet</span>
      )}
      {row.forked_from && (
        <span
          className="badge"
          title={`Forked from ${row.forked_from.slug}@${row.forked_from.version}`}
        >
          forked
        </span>
      )}
    </div>
  )
}

export function DesignSystemFoot({
  row,
  hostConfigured,
}: {
  row: DesignSystem
  hostConfigured: boolean
}) {
  return (
    <div className="dsg-card__foot">
      <span className="dsg-card__owner" title={row.owner_email ?? undefined}>
        {row.owner_email}
      </span>
      {row.guide_url && row.head_version ? (
        <a href={row.guide_url} target="_blank" rel="noopener noreferrer">
          Style guide ↗
        </a>
      ) : (
        !hostConfigured && <span>no reader host configured</span>
      )}
    </div>
  )
}

export function DesignSystemCard({
  row,
  hostConfigured,
}: {
  row: DesignSystem
  hostConfigured: boolean
}) {
  return (
    <article className="dsg-card" data-design-system={row.slug}>
      <div className="dsg-card__head">
        <div>
          <h2 className="dsg-card__name">{row.name}</h2>
          <code className="dsg-card__slug">{row.slug}</code>
        </div>
        <DesignSystemBadges row={row} />
      </div>
      {row.description && <p className="dsg-card__desc">{row.description}</p>}
      <DesignSystemFoot row={row} hostConfigured={hostConfigured} />
    </article>
  )
}

export function designSystemColumns(hostConfigured: boolean): Column<DesignSystem>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      cell: (row) => (
        <>
          <div className="dsg-card__name">{row.name}</div>
          <code className="dsg-card__slug">{row.slug}</code>
        </>
      ),
    },
    {
      id: 'version',
      header: 'Version',
      cell: (row) => <DesignSystemBadges row={row} />,
    },
    {
      id: 'owner',
      header: 'Owner',
      cell: (row) => row.owner_email,
    },
    {
      id: 'guide',
      header: 'Style guide',
      cell: (row) =>
        row.guide_url && row.head_version ? (
          <a href={row.guide_url} target="_blank" rel="noopener noreferrer">
            Style guide ↗
          </a>
        ) : (
          !hostConfigured && 'no reader host configured'
        ),
    },
  ]
}
