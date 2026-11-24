import { AppLink } from '../../patterns/AppLink'
import { Badge, Button, Tooltip, TooltipProvider } from '@keboola/design'
import {
  FactList,
  IndexBody,
  KindGlyph,
  StatusMark,
  TIER_LABEL,
  type Column,
  type DetailSection,
  type Fact,
  useNarrow,
} from '../../patterns'
import type { ApiClient } from '../../api/client'
import { deliveryLines } from './delivery'
import { GroupVisibility } from './GroupVisibility'
import { ageAgo, editHref } from './format'
import type { OverviewShare, OverviewTable, PackageOverview } from './types'
import { StateView } from '../../patterns/StateView'
import { pluralize } from '../../patterns/pluralize'

function ShareRow({ share, isFrom }: { share: OverviewShare; isFrom: boolean }) {
  const who = share.is_everyone
    ? 'the whole company — every account'
    : pluralize(share.member_count, 'member', 'members')
  const tier = TIER_LABEL[share.requirement === 'required' ? 'required' : 'available']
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
  const label = t.display_name || t.name
  const code = label === t.name ? t.bucket : t.id
  return (
    <>
      <strong>{label}</strong>
      {code && (
        <div className="apd-bucket">
          <code>{code}</code>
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

const PASSTHROUGH_HELP =
  'Reads run as each person, with their own permissions in the source. The source decides what they see; access policies can only narrow it.'

function accessCell(t: OverviewTable) {
  const badges = []
  if (t.has_access_policy)
    badges.push(
      <Tooltip
        key="policy"
        tooltip={t.access_policy_note || 'Filters rows or hides columns per reader.'}
        placement="top"
      >
        <AppLink href={`/admin/tables?edit=${encodeURIComponent(t.id)}`}>
          <Badge color="gray-inverse">Access policy</Badge>
        </AppLink>
      </Tooltip>,
    )
  if (t.enforcement === 'passthrough')
    badges.push(
      <Tooltip key="passthrough" tooltip={PASSTHROUGH_HELP} placement="top">
        <Badge color="gray-inverse">Passthrough</Badge>
      </Tooltip>,
    )
  if (badges.length === 0) return null
  return (
    <TooltipProvider>
      <span className="tw:inline-flex tw:flex-wrap tw:gap-1">{badges}</span>
    </TooltipProvider>
  )
}

function syncedCell(t: OverviewTable) {
  return t.age_minutes != null ? ageAgo(t.age_minutes) : <span className="apd-nil">never</span>
}

const tableColumns: Column<OverviewTable>[] = [
  { id: 'table', header: 'Table', cell: tableCell },
  { id: 'mode', header: 'Mode', className: 'apd-mode', cell: modeCell },
  { id: 'access', header: 'Access', cell: accessCell },
  { id: 'synced', header: 'Synced', className: 'apd-synced', cell: syncedCell },
]

function TableCard({ table }: { table: OverviewTable }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:min-w-0 tw:break-words">{tableCell(table)}</div>
      {accessCell(table)}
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

function detailFacts(overview: PackageOverview): Fact[] {
  const { package: pkg, source_types } = overview
  return [
    ...(source_types.length ? [{ label: 'Source', value: source_types.join(', ') }] : []),
    ...(pkg.category ? [{ label: 'Category', value: pkg.category }] : []),
  ]
}

/** Tables + Sharing (with the delivery read-out inside it) — the left,
    "things you act on" column of the page's `.apd-cols`. */
export function mainSections(overview: PackageOverview, api: ApiClient): DetailSection[] {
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
        <Button asChild size="small">
          <AppLink href={editHref(pkg.id)}>+ Add tables</AppLink>
        </Button>
      ),
      body:
        tables.length > 0 ? (
          <PackageTables tables={tables} />
        ) : (
          <StateView
            state="empty"
            message="No tables yet. Add tables so members of granted groups get them."
          />
        ),
    },
    {
      id: 'apd-sharing',
      title: 'Sharing',
      meta: 'who can use this package',
      actions: (
        <Button asChild size="small" variant="secondary">
          <AppLink href={editHref(pkg.id)}>Edit access</AppLink>
        </Button>
      ),
      body: (
        <>
          <div id="apd-share-rows">
            {sharing.length > 0 ? (
              ordered.map((s) => (
                <ShareRow key={s.group_id} share={s} isFrom={fromGroup === s.group_id} />
              ))
            ) : (
              <StateView state="empty" message="Not shared with any group yet." />
            )}
          </div>
          {sharing.length > 0 && (
            <div className="apd-delivery" id="apd-delivery">
              {deliveryLines(sharing, overview.delivery).map((line, i) => (
                <div className="apd-d-line" key={i}>
                  {line.kind === 'stale' && <StatusMark tone="needs-you" bare />}
                  <span>
                    {line.href ? <AppLink href={line.href}>{line.text}</AppLink> : line.text}
                  </span>
                </div>
              ))}
            </div>
          )}
          <GroupVisibility api={api} tables={tables} sharing={ordered} />
        </>
      ),
      footer: (
        <>
          The same grants are editable from each{' '}
          <AppLink href="/admin/access">group's Access workspace</AppLink> — one relationship, two
          ends.
        </>
      ),
    },
  ]
}

export function asideSections(overview: PackageOverview): DetailSection[] {
  const facts = detailFacts(overview)
  if (facts.length === 0) return []
  return [
    {
      id: 'apd-details',
      title: 'Details',
      body: <FactList facts={facts} />,
    },
  ]
}
