import { Badge } from '@keboola/design'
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

const GUIDE_LINK_CLASS =
  'tw:shrink-0 tw:whitespace-nowrap tw:font-medium tw:text-success tw:no-underline tw:hover:underline'

function StyleGuideLink({ href }: { href: string }) {
  return (
    <a className={GUIDE_LINK_CLASS} href={href} target="_blank" rel="noopener noreferrer">
      Style guide ↗
    </a>
  )
}

export function DesignSystemBadges({ row }: { row: DesignSystem }) {
  return (
    <div className="tw:flex tw:shrink-0 tw:flex-wrap tw:items-center tw:gap-1.5">
      {row.head_version ? (
        <Badge variant="pill" color="green-inverse">
          v{row.head_version}
        </Badge>
      ) : (
        <Badge variant="pill" color="amber-inverse">
          no version yet
        </Badge>
      )}
      {row.forked_from && (
        <Badge
          variant="pill"
          color="gray-inverse"
          title={`Forked from ${row.forked_from.slug}@${row.forked_from.version}`}
        >
          forked
        </Badge>
      )}
    </div>
  )
}

function DesignSystemTitle({ row }: { row: DesignSystem }) {
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
      <h2 className="tw:m-0 tw:truncate tw:text-base tw:font-semibold tw:leading-tight tw:text-foreground">
        {row.name}
      </h2>
      <span className="tw:truncate tw:font-mono tw:text-xs tw:text-muted-foreground">
        {row.slug}
      </span>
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
    <div className="tw:mt-auto tw:flex tw:items-center tw:justify-between tw:gap-3 tw:border-t tw:border-border tw:pt-3 tw:text-xs tw:text-muted-foreground">
      <span className="tw:min-w-0 tw:truncate" title={row.owner_email ?? undefined}>
        {row.owner_email}
      </span>
      {row.guide_url && row.head_version ? (
        <StyleGuideLink href={row.guide_url} />
      ) : (
        !hostConfigured && <span className="tw:shrink-0">no reader host configured</span>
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
    <div className="tw:flex tw:h-full tw:flex-col tw:gap-3">
      <div className="tw:flex tw:items-start tw:justify-between tw:gap-3">
        <DesignSystemTitle row={row} />
        <DesignSystemBadges row={row} />
      </div>
      {row.description && (
        <p className="tw:m-0 tw:text-sm tw:leading-relaxed tw:text-muted-foreground">
          {row.description}
        </p>
      )}
      <DesignSystemFoot row={row} hostConfigured={hostConfigured} />
    </div>
  )
}

export function designSystemColumns(hostConfigured: boolean): Column<DesignSystem>[] {
  return [
    {
      id: 'name',
      header: 'Name',
      cell: (row) => <DesignSystemTitle row={row} />,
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
          <StyleGuideLink href={row.guide_url} />
        ) : (
          !hostConfigured && 'no reader host configured'
        ),
    },
  ]
}
