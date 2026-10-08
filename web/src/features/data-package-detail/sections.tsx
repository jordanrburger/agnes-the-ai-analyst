import {
  FactList,
  IndexBody,
  KindGlyph,
  type Column,
  type DetailSection,
  type Fact,
  useNarrow,
} from '../../patterns'
import { deliveryLines } from './delivery'
import type { OverviewShare, OverviewTable, PackageOverview } from './types'

const editHref = (packageId: string) => `/admin/data-packages/${encodeURIComponent(packageId)}/edit`
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

function ageAgo(minutes: number): string {
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 2880) return `${Math.floor(minutes / 60)} h ago`
  return `${Math.floor(minutes / 1440)} d ago`
}

function ShareRow({ share, isFrom }: { share: OverviewShare; isFrom: boolean }) {
  const who = share.is_everyone
    ? 'the whole company — every account'
    : plural(share.member_count, 'member', 'members')
  const tier = share.requirement === 'required' ? 'gets it automatically' : 'can add it themselves'
  return (
    <div className={'apd-share-row' + (isFrom ? ' is-from' : '')} data-share-group={share.group_id}>
      <div
        className={'apd-ava' + (share.is_everyone ? ' is-everyone' : '')}
        role="img"
        aria-label="Group"
      >
        <KindGlyph kind="group" />
      </div>
      <div className="apd-share-row__txt">
        <div className="apd-g-name">
          {share.group_name}
          {isFrom && <span className="apd-g-from">you came from here</span>}
        </div>
        <div className="apd-g-sub">
          {who} · {tier}
        </div>
      </div>
    </div>
  )
}

function tableCell(t: OverviewTable) {
  return (
    <>
      <strong>{t.name}</strong>
      {t.bucket && (
        <div className="apd-bucket">
          <code>{t.bucket}</code>
        </div>
      )}
      {t.missing && <div className="apd-missing">no longer in the table registry</div>}
    </>
  )
}

function modeCell(t: OverviewTable) {
  return (
    <>
      {t.mode.label}
      <code>{t.mode.word}</code>
    </>
  )
}

function syncedCell(t: OverviewTable) {
  return t.age_minutes != null ? ageAgo(t.age_minutes) : <span className="apd-nil">never</span>
}

const tableColumns: Column<OverviewTable>[] = [
  { id: 'table', header: 'Table', cell: tableCell },
  { id: 'mode', header: 'Mode', className: 'apd-mode', cell: modeCell },
  { id: 'synced', header: 'Synced', className: 'apd-synced', cell: syncedCell },
]

/* A phone cut the Synced column off past the right edge (TEAG-367), so each
   table stacks as a card there: the name, then its mode and sync age. */
function TableCard({ table }: { table: OverviewTable }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:min-w-0 tw:break-words">{tableCell(table)}</div>
      <div className="tw:text-sm">
        <span className="apd-mode">{modeCell(table)}</span>
        {' · '}
        {table.age_minutes != null ? (
          `synced ${ageAgo(table.age_minutes)}`
        ) : (
          <span className="apd-nil">never synced</span>
        )}
      </div>
    </div>
  )
}

function PackageTables({ tables }: { tables: OverviewTable[] }) {
  const narrow = useNarrow()
  return (
    <IndexBody
      columns={tableColumns}
      rows={tables}
      rowKey={(t) => t.id}
      state="ready"
      tableClassName="ds-table"
      messages={{ loading: null, empty: null }}
      view={narrow ? 'cards' : 'table'}
      card={(t) => <TableCard table={t} />}
    />
  )
}

function glanceFacts(overview: PackageOverview): Fact[] {
  const {
    package: pkg,
    tables,
    sharing,
    source_types,
    delivery,
    newest_sync_age_minutes,
  } = overview
  return [
    { label: 'Source', value: source_types.length ? source_types.join(', ') : '—' },
    { label: 'Tables', value: tables.length, tone: tables.length === 0 ? 'warn' : undefined },
    { label: 'Category', value: pkg.category || '—' },
    { label: 'Status', value: pkg.status || 'prod' },
    {
      label: 'Freshness',
      value: newest_sync_age_minutes == null ? 'never synced' : ageAgo(newest_sync_age_minutes),
    },
    {
      id: 'apd-fact-groups',
      label: 'Shared with',
      tone: sharing.length === 0 ? 'warn' : undefined,
      value: plural(sharing.length, 'group', 'groups'),
    },
    {
      id: 'apd-fact-reach',
      label: 'Reaches',
      tone: delivery.withheld ? 'warn' : undefined,
      value:
        delivery.withheld === 'hidden'
          ? 'Nobody — draft'
          : delivery.withheld === 'undeliverable'
            ? 'Nobody yet — coming soon'
            : `${delivery.auto_people} automatically`,
    },
    ...(pkg.owner_name ? [{ label: 'Owner', value: pkg.owner_name }] : []),
  ]
}

/** Tables + Sharing (with the delivery read-out inside it) — the left,
    "things you act on" column of the page's `.apd-cols`. */
export function mainSections(overview: PackageOverview): DetailSection[] {
  const { package: pkg, tables, sharing, group } = overview
  const fromGroup = group?.group_id ?? null
  const ordered = fromGroup
    ? [...sharing].sort(
        (a, b) => (b.group_id === fromGroup ? 1 : 0) - (a.group_id === fromGroup ? 1 : 0),
      )
    : sharing

  return [
    {
      id: 'apd-tables',
      title: 'Tables',
      meta: <span id="apd-count">{tables.length} in this package</span>,
      actions: (
        <a className="btn btn-primary btn-sm" href={editHref(pkg.id)}>
          + Add tables
        </a>
      ),
      body:
        tables.length > 0 ? (
          <PackageTables tables={tables} />
        ) : (
          <div className="dsec-empty" id="apd-empty">
            <strong>No tables yet</strong> A table reaches analysts only through a package — this
            one carries none, so it reaches nobody.
          </div>
        ),
    },
    {
      id: 'apd-sharing',
      title: 'Sharing',
      meta: 'who can use this package',
      actions: (
        <a className="btn btn-secondary btn-sm" href={editHref(pkg.id)}>
          Edit access
        </a>
      ),
      body: (
        <>
          <div id="apd-share-rows">
            {sharing.length > 0 ? (
              ordered.map((s) => (
                <ShareRow key={s.group_id} share={s} isFrom={fromGroup === s.group_id} />
              ))
            ) : (
              <p className="apg-sec-desc" style={{ margin: 0 }}>
                Shared with nobody — no analyst can see this package yet.
              </p>
            )}
          </div>
          <div className="apd-delivery" id="apd-delivery">
            {deliveryLines(sharing, overview.delivery).map((line, i) => (
              <div className="apd-d-line" key={i}>
                <span className={`apd-dot apd-dot--${line.kind}`} />
                <span>{line.href ? <a href={line.href}>{line.text}</a> : line.text}</span>
              </div>
            ))}
          </div>
        </>
      ),
      footer: (
        <>
          The same grants are editable from each{' '}
          <a href="/admin/access">group's Access workspace</a> — one relationship, two ends.
        </>
      ),
    },
  ]
}

/** At a glance + Appears as — the right, "standing facts" column. */
export function asideSections(overview: PackageOverview): DetailSection[] {
  const pkg = overview.package
  return [
    {
      id: 'apd-glance',
      title: 'At a glance',
      body: <FactList facts={glanceFacts(overview)} />,
    },
    {
      id: 'apd-appears-as',
      title: 'Appears as',
      body: (
        <>
          <p className="apg-sec-desc" style={{ marginBottom: 10 }}>
            How analysts find this package in their Library — its name, icon, category and
            description are what they read before adding it.
          </p>
          <a className="btn btn-secondary btn-sm" href={editHref(pkg.id)}>
            Edit details…
          </a>{' '}
          {pkg.slug && (
            <a className="btn btn-secondary btn-sm" href={`/catalog/p/${pkg.slug}?from=admin`}>
              Open analyst page →
            </a>
          )}
        </>
      ),
    },
  ]
}
