import type { ReactNode } from 'react'
import { KindGlyph, type DetailSection } from '../../patterns'
import { deliveryLines } from './delivery'
import type { OverviewShare, PackageOverview } from './types'

const editHref = (packageId: string) => `/admin/data-packages/${encodeURIComponent(packageId)}/edit`
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/** Same three-bucket age phrasing the legacy template computes twice (once
    per table row, once for the "At a glance" freshness fact) — `suffix` is
    the one place the two wordings differ ("min ago" vs "min ago", but
    "never" vs "never synced" for the null case, handled by each caller). */
function ageAgo(minutes: number): string {
  if (minutes < 60) return `${minutes} min ago`
  if (minutes < 2880) return `${Math.floor(minutes / 60)} h ago`
  return `${Math.floor(minutes / 1440)} d ago`
}

function Fact({
  label,
  value,
  warn,
  id,
}: {
  label: string
  value: ReactNode
  warn?: boolean
  id?: string
}) {
  return (
    <div className="apd-fact">
      <span className="apd-fact__k">{label}</span>
      <span className={'apd-fact__v' + (warn ? ' is-warn' : '')} id={id}>
        {value}
      </span>
    </div>
  )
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

/** Tables + Sharing (with the delivery read-out inside it) — the left,
    "things you act on" column of admin_package_detail.html's `.apd-cols`. */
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
          <div className="apd-tablewrap data-table-wrap">
            <table className="ds-table">
              <thead>
                <tr>
                  <th>Table</th>
                  <th>Mode</th>
                  <th>Synced</th>
                </tr>
              </thead>
              <tbody>
                {tables.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <strong>{t.name}</strong>
                      {t.bucket && (
                        <div className="apd-bucket">
                          <code>{t.bucket}</code>
                        </div>
                      )}
                      {t.missing && (
                        <div className="apd-missing">no longer in the table registry</div>
                      )}
                    </td>
                    <td className="apd-mode">
                      {t.mode.label}
                      <code>{t.mode.word}</code>
                    </td>
                    <td className="apd-synced">
                      {t.age_minutes != null ? (
                        ageAgo(t.age_minutes)
                      ) : (
                        <span className="apd-nil">never</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="dsec-empty" id="apd-empty">
            {/* The space stands in for the Jinja template's line break between the two; without
                it the copied text reads "No tables yetA table…". */}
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
  const {
    package: pkg,
    tables,
    sharing,
    source_types,
    delivery,
    newest_sync_age_minutes,
  } = overview
  return [
    {
      id: 'apd-glance',
      title: 'At a glance',
      body: (
        <div className="apd-facts">
          <Fact label="Source" value={source_types.length ? source_types.join(', ') : '—'} />
          <Fact label="Tables" value={tables.length} warn={tables.length === 0} />
          <Fact label="Category" value={pkg.category || '—'} />
          <Fact label="Status" value={pkg.status || 'prod'} />
          <Fact
            label="Freshness"
            value={
              newest_sync_age_minutes == null ? 'never synced' : ageAgo(newest_sync_age_minutes)
            }
          />
          <Fact
            id="apd-fact-groups"
            label="Shared with"
            warn={sharing.length === 0}
            value={plural(sharing.length, 'group', 'groups')}
          />
          <Fact
            id="apd-fact-reach"
            label="Reaches"
            warn={Boolean(delivery.withheld)}
            value={
              delivery.withheld === 'hidden'
                ? 'Nobody — draft'
                : delivery.withheld === 'undeliverable'
                  ? 'Nobody yet — coming soon'
                  : `${delivery.auto_people} automatically`
            }
          />
          {pkg.owner_name && <Fact label="Owner" value={pkg.owner_name} />}
        </div>
      ),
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
