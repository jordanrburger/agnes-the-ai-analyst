import type { ReactNode } from 'react'
import {
  KindGlyph,
  type ActionsColumn,
  type Column,
  type Facet,
  type FlatGrouping,
  type FlatOrdering,
} from '../../patterns'
import type { OverviewDomain, OverviewPackage, OverviewShare } from './types'

function WarnGlyph() {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path
        d="M12 4.5 21 19.5H3L12 4.5Z"
        stroke="currentColor"
        strokeWidth={1.8}
        strokeLinejoin="round"
      />
      <path
        d="M12 10v3.5M12 16.4v.2"
        stroke="currentColor"
        strokeWidth={1.8}
        strokeLinecap="round"
      />
    </svg>
  )
}

function DataGlyph() {
  return (
    <svg viewBox="0 0 24 24" fill="none">
      <ellipse cx={12} cy={6} rx={7.5} ry={3} stroke="currentColor" strokeWidth={1.7} />
      <path
        d="M4.5 6v12c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V6"
        stroke="currentColor"
        strokeWidth={1.7}
      />
      <path
        d="M4.5 12c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3"
        stroke="currentColor"
        strokeWidth={1.7}
      />
    </svg>
  )
}

function MemoryGlyph() {
  return (
    <svg viewBox="0 0 24 24" fill="none">
      <path
        d="M12 4c-2 0-3.5 1.4-3.5 3.2 0 .3 0 .6.1.9C7.2 8.6 6.3 9.8 6.3 11.3c0 1 .4 1.9 1.1 2.5-.2.4-.3.9-.3 1.4 0 1.8 1.5 3.2 3.4 3.2.6 0 1.1-.1 1.5-.4V4Z"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
      <path
        d="M12 4c2 0 3.5 1.4 3.5 3.2 0 .3 0 .6-.1.9 1.4.5 2.3 1.7 2.3 3.2 0 1-.4 1.9-1.1 2.5.2.4.3.9.3 1.4 0 1.8-1.5 3.2-3.4 3.2-.6 0-1.1-.1-1.5-.4"
        stroke="currentColor"
        strokeWidth={1.6}
        strokeLinejoin="round"
      />
    </svg>
  )
}

function NameCell({
  href,
  glyph,
  name,
  description,
}: {
  href: string
  glyph: 'data' | 'memory'
  name: string
  description: string
}) {
  return (
    <a className="adp-row__name" href={href}>
      <span className={`adp-row__glyph adp-row__glyph--${glyph}`} aria-hidden="true">
        {glyph === 'data' ? <DataGlyph /> : <MemoryGlyph />}
      </span>
      <span className="adp-row__text">
        <b>{name}</b>
        {description ? (
          <>
            {' '}
            <span className="adp-row__desc">{description}</span>
          </>
        ) : null}
      </span>
    </a>
  )
}

/** The `share_readout` macro: one group is named, several are counted (the
    names ride the title), none reads Not shared. The tier is deliberately not
    here — it is per grant, so any single value is false for some group. */
export function shareReadout(shares: OverviewShare[]): ReactNode {
  if (shares.length === 0) {
    return (
      <span
        className="fbar-card__access fbar-card__access--fixed adp-share--none"
        title="No group has been granted this — it appears in nobody's Library"
      >
        <WarnGlyph />
        <span>Not shared</span>
      </span>
    )
  }
  return (
    <span
      className="fbar-card__access fbar-card__access--fixed"
      title={shares.map((s) => s.group_name).join(', ')}
    >
      <span className="ds-groupglyph" role="img" aria-label="Group">
        <KindGlyph kind="group" />
      </span>
      <span>{shares.length === 1 ? shares[0]?.group_name : `${shares.length} groups`}</span>
    </span>
  )
}

export const PACKAGE_COLUMNS: Column<OverviewPackage>[] = [
  {
    id: 'pkg',
    header: 'Package',
    col: { className: 'adp-col--pkg' },
    cell: (p) => (
      <NameCell href={p.drilldown_url} glyph="data" name={p.name} description={p.description} />
    ),
  },
  {
    id: 'tables',
    header: 'Tables',
    headTitle: 'Tables assigned to this package — a package with none delivers nothing',
    col: { className: 'adp-col--tables' },
    // An empty package outranks its sharing: it delivers nothing however it
    // is shared, and the link is the fix.
    cell: (p) =>
      p.table_count === 0 ? (
        <a
          className="adp-chip adp-chip--warn"
          href={`/admin/tables?assign_to=${encodeURIComponent(p.id)}`}
          title="This package carries no tables — nothing is delivered until it does"
        >
          <WarnGlyph />
          <span>None</span>
        </a>
      ) : (
        <span className="adp-num">{p.table_count}</span>
      ),
  },
  {
    id: 'cat',
    header: 'Category',
    className: 'adp-cell--cat',
    headClassName: 'adp-cell--cat',
    col: { className: 'adp-col--cat' },
    cell: (p) =>
      p.category ? (
        <span className="adp-cat">{p.category}</span>
      ) : (
        <span className="adp-none">—</span>
      ),
  },
  {
    id: 'shared',
    header: 'Shared with',
    headTitle: 'Groups this package is granted to, and what it does in their workspace',
    col: { className: 'adp-col--shared' },
    cell: (p) => shareReadout(p.sharing),
  },
]

export const PACKAGE_ACTIONS_COLUMN: ActionsColumn = {
  className: 'adp-cell--act',
  headClassName: 'adp-cell--act',
  col: { className: 'adp-col--act' },
}

/** Edit goes to the builder — the same place "+ New package" goes. */
export function packageRowActions(p: OverviewPackage): ReactNode {
  return (
    <a
      className="btn btn-secondary btn-sm"
      href={`/admin/data-packages/${encodeURIComponent(p.id)}/edit?from=admin`}
      title="Edit name, description, category and tables"
    >
      Edit
    </a>
  )
}

export const DOMAIN_COLUMNS: Column<OverviewDomain>[] = [
  {
    id: 'domain',
    header: 'Domain',
    col: { width: '52%' },
    cell: (d) => (
      <NameCell href={d.drilldown_url} glyph="memory" name={d.name} description={d.description} />
    ),
  },
  {
    id: 'items',
    header: 'Items',
    headTitle: 'Memory items in this domain — a domain with none delivers nothing',
    col: { width: '14%' },
    cell: (d) =>
      d.items_count === 0 ? (
        <span className="adp-chip adp-chip--warn" title="This domain holds no memory items yet">
          <span>None</span>
        </span>
      ) : (
        <span className="adp-num">{d.items_count}</span>
      ),
  },
  {
    id: 'shared',
    header: 'Shared with',
    headTitle: 'Groups this domain is granted to, and what it does in their workspace',
    col: { width: '34%' },
    cell: (d) => shareReadout(d.sharing),
  },
]

export interface FlatEntry {
  id: string
  kind: 'Data package' | 'Memory domain'
  name: string
  description: string
  href: string
  contents: number
  sharing: OverviewShare[]
  package?: OverviewPackage
}

export const flatPackage = (p: OverviewPackage): FlatEntry => ({
  id: `package:${p.id}`,
  kind: 'Data package',
  name: p.name,
  description: p.description,
  href: p.drilldown_url,
  contents: p.table_count,
  sharing: p.sharing,
  package: p,
})

export const flatDomain = (d: OverviewDomain): FlatEntry => ({
  id: `domain:${d.id}`,
  kind: 'Memory domain',
  name: d.name,
  description: d.description,
  href: d.drilldown_url,
  contents: d.items_count,
  sharing: d.sharing,
})

export const FLAT_COLUMNS: Column<FlatEntry>[] = [
  {
    id: 'name',
    header: 'Name',
    col: { width: '40%' },
    cell: (e) => (
      <NameCell
        href={e.href}
        glyph={e.kind === 'Data package' ? 'data' : 'memory'}
        name={e.name}
        description={e.description}
      />
    ),
  },
  { id: 'kind', header: 'Kind', col: { width: '14%' }, cell: (e) => e.kind },
  {
    id: 'contents',
    header: 'Contents',
    col: { width: '14%' },
    cell: (e) =>
      e.contents === 0 && e.package ? (
        <a
          className="adp-chip adp-chip--warn"
          href={`/admin/tables?assign_to=${encodeURIComponent(e.package.id)}`}
          title="This package carries no tables — nothing is delivered until it does"
        >
          <WarnGlyph />
          <span>None</span>
        </a>
      ) : e.contents === 0 ? (
        <span className="adp-chip adp-chip--warn">
          <span>None</span>
        </span>
      ) : (
        <span className="adp-num">
          {e.contents}{' '}
          {e.kind === 'Data package'
            ? e.contents === 1
              ? 'table'
              : 'tables'
            : e.contents === 1
              ? 'item'
              : 'items'}
        </span>
      ),
  },
  {
    id: 'shared',
    header: 'Shared with',
    col: { width: '32%' },
    cell: (e) => shareReadout(e.sharing),
  },
]

export const flatRowActions = (e: FlatEntry): ReactNode =>
  e.package ? packageRowActions(e.package) : null

export const FLAT_GROUPINGS: FlatGrouping<FlatEntry>[] = [
  {
    id: 'sharing',
    label: 'Sharing',
    groupOf: (e) => (e.sharing.length ? 'Shared' : 'Not shared'),
    order: ['Not shared', 'Shared'],
  },
]

export const FLAT_ORDERINGS: FlatOrdering<FlatEntry>[] = [
  { id: 'name', label: 'Name', compare: (a, b) => a.name.localeCompare(b.name) },
  {
    id: 'contents',
    label: 'Contents, most first',
    compare: (a, b) => b.contents - a.contents || a.name.localeCompare(b.name),
  },
]

// ── Facets and search ─────────────────────────────────────────────────────

const TIER: Record<OverviewShare['requirement'], string> = {
  required: 'Automatic',
  available: 'Optional',
}

/** A SET: a package can be Automatic for one group and Optional for another,
    so selecting Automatic keeps every row that is automatic for SOMEBODY.
    Empty when unshared — Sharing already says that. */
export const tierSet = (shares: OverviewShare[]) =>
  [...new Set(shares.map((s) => TIER[s.requirement]))].sort()

const sharedFacet = <T extends { sharing: OverviewShare[] }>(): Facet<T> => ({
  key: 'shared',
  label: 'Sharing',
  values: (r) => [r.sharing.length ? 'Shared' : 'Not shared'],
})

const tierFacet = <T extends { sharing: OverviewShare[] }>(): Facet<T> => ({
  key: 'tier',
  label: 'Access for any group',
  multi: true,
  values: (r) => tierSet(r.sharing),
})

export const PACKAGE_FACETS: Facet<OverviewPackage>[] = [
  sharedFacet(),
  { key: 'contents', label: 'Contents', values: (p) => [p.table_count ? 'Has contents' : 'Empty'] },
  tierFacet(),
  { key: 'cat', label: 'Category', values: (p) => (p.category ? [p.category] : []) },
]

export const DOMAIN_FACETS: Facet<OverviewDomain>[] = [
  sharedFacet(),
  { key: 'contents', label: 'Contents', values: (d) => [d.items_count ? 'Has contents' : 'Empty'] },
  tierFacet(),
]

export const matchesPackage = (p: OverviewPackage, term: string) =>
  `${p.name} ${p.description} ${p.category ?? ''}`.toLowerCase().includes(term.toLowerCase())

export const matchesDomain = (d: OverviewDomain, term: string) =>
  `${d.name} ${d.description}`.toLowerCase().includes(term.toLowerCase())
