import type { DetailSection } from '../../patterns'
import { Note } from '../../patterns'
import { dateOnly, formatBytes, latestSync, queryModes } from './format'
import type { DataPackageDetail, DataPackageDetailTable } from './types'

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="pkg-fact">
      <span className="pkg-fact__k">{label}</span>
      <span className="pkg-fact__v">{value}</span>
    </div>
  )
}

function TableRow({ table }: { table: DataPackageDetailTable }) {
  const mode = table.query_mode || 'local'
  const size = formatBytes(table.size_bytes)
  const synced = dateOnly(table.last_sync)
  const hasDocs =
    Boolean(table.grain) ||
    table.platforms.length > 0 ||
    Boolean(table.partition_col) ||
    Boolean(table.history) ||
    table.gotchas.length > 0 ||
    table.sample_questions.length > 0

  return (
    <details className="pkg-table-row" data-table-id={table.id}>
      <summary>
        <a
          className="pkg-table-row__name"
          href={`/catalog/t/${encodeURIComponent(table.id)}`}
          onClick={(e) => e.stopPropagation()}
        >
          {table.name}
        </a>
        <span className={`qm-badge qm-${mode}`}>{mode}</span>
        {table.description && <span className="pkg-table-row__desc">{table.description}</span>}
        <span className="pkg-table-row__meta">
          {synced || '—'}
          {size && ` · ${size}`}
        </span>
      </summary>
      <div className="pkg-table-detail">
        <div
          className={
            'pkg-table-panel' + (table.sample_questions.length > 0 ? ' pkg-table-panel--split' : '')
          }
        >
          <div className="pkg-table-panel__facts">
            <dl>
              {table.grain && (
                <>
                  <dt>Grain</dt>
                  <dd>{table.grain}</dd>
                </>
              )}
              {table.platforms.length > 0 && (
                <>
                  <dt>Platforms</dt>
                  <dd>{table.platforms.join(' · ')}</dd>
                </>
              )}
              {table.partition_col && (
                <>
                  <dt>Partition</dt>
                  <dd>
                    <code>{table.partition_col}</code>
                  </dd>
                </>
              )}
              {table.history && (
                <>
                  <dt>History</dt>
                  <dd>{table.history}</dd>
                </>
              )}
            </dl>
          </div>
          {table.sample_questions.length > 0 && (
            <div className="pkg-table-panel__ask">
              <div className="pkg-questions">
                <div className="pkg-questions__label">Try one of these</div>
                <ul className="pkg-questions-list">
                  {table.sample_questions.map((q, i) => (
                    <li key={i}>{q}</li>
                  ))}
                </ul>
              </div>
            </div>
          )}
          {table.gotchas.length > 0 && (
            <div className="pkg-table-panel__notes">
              {table.gotchas.map((g, i) => {
                const isKey = g.key === true
                const body = typeof g.body === 'string' ? g.body : ''
                return (
                  <div key={i} className="pkg-gotcha" data-gotcha={isKey ? 'key' : undefined}>
                    {isKey && <span className="pkg-gotcha__label">Key gotcha</span>}
                    {body}
                  </div>
                )
              })}
            </div>
          )}
          {!hasDocs && (
            <div className="pkg-table-panel__empty">
              No extended documentation yet for this table.
            </div>
          )}
        </div>
      </div>
    </details>
  )
}

export function mainSections(pkg: DataPackageDetail): DetailSection[] {
  const sections: DetailSection[] = []

  if (pkg.when_to_use.length > 0 || pkg.when_not_to_use.length > 0) {
    sections.push({
      id: 'pkg-use-skip',
      title: 'When to reach for it',
      body: (
        <div className="pkg-use-skip">
          {pkg.when_to_use.length > 0 && (
            <div className="pkg-use-skip__col">
              <h4>Use it when</h4>
              <ul>
                {pkg.when_to_use.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
            </div>
          )}
          {pkg.when_not_to_use.length > 0 && (
            <div className="pkg-use-skip__col">
              <h4>Skip it when</h4>
              <ul>
                {pkg.when_not_to_use.map((b, i) => (
                  <li key={i}>{b}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      ),
    })
  }

  sections.push({
    id: 'pkg-tables',
    title: 'Tables in this package',
    body:
      pkg.tables.length > 0 ? (
        <>
          {pkg.tables.map((t) => (
            <TableRow key={t.id} table={t} />
          ))}
        </>
      ) : (
        <p className="pkg-table-panel__empty">No tables in this package yet.</p>
      ),
  })

  if (pkg.example_questions.length > 0) {
    sections.push({
      id: 'pkg-example-questions',
      title: 'Example questions you can ask',
      body: (
        <ul>
          {pkg.example_questions.map((q, i) => (
            <li key={i}>{q}</li>
          ))}
        </ul>
      ),
    })
  }

  return sections
}

export function asideSections(pkg: DataPackageDetail, isAdmin: boolean): DetailSection[] {
  const sections: DetailSection[] = []

  if (pkg.long_description) {
    sections.push({
      id: 'pkg-about',
      title: 'About this package',
      body: <div className="detail-prose">{pkg.long_description}</div>,
    })
  }

  const totalSize = formatBytes(pkg.total_size_bytes)
  const lastUpdated = latestSync(pkg.tables)
  const modes = queryModes(pkg.tables)
  sections.push({
    id: 'pkg-facts',
    title: '',
    body: (
      <div className="pkg-facts">
        <Fact label="Tables" value={String(pkg.tables.length)} />
        {totalSize && <Fact label="Local size" value={totalSize} />}
        {lastUpdated && <Fact label="Last updated" value={lastUpdated} />}
        {pkg.category && <Fact label="Category" value={pkg.category} />}
        {modes.length > 0 && <Fact label="Query modes" value={modes.join(' · ')} />}
      </div>
    ),
  })

  if (pkg.owner_name) {
    sections.push({
      id: 'pkg-owner',
      title: 'Owner',
      body: (
        <div className="pkg-owner">
          <div className="pkg-owner__name">{pkg.owner_name}</div>
          {pkg.owner_team && <div className="pkg-owner__team">{pkg.owner_team}</div>}
        </div>
      ),
    })
  }

  sections.push({
    id: 'pkg-availability',
    title: 'Availability',
    body:
      pkg.effective_requirement === 'required' ? (
        <Note tone="neutral">
          <b>Automatic — always downloaded.</b> Set to Automatic for your groups, so{' '}
          <code>agnes pull</code> always keeps a local copy.
        </Note>
      ) : pkg.materialized ? (
        <Note tone="neutral">
          <b>Downloaded locally.</b> <code>agnes pull</code> keeps these tables on your laptop.
        </Note>
      ) : (
        <Note tone="warn">
          <b>Not downloaded.</b> You have access to this package. Download it to query the tables
          locally.
        </Note>
      ),
  })

  if (isAdmin) {
    sections.push({
      id: 'pkg-manage',
      title: 'Managing it',
      body: (
        <a
          className="btn btn-secondary"
          href={`/admin/data-packages/${encodeURIComponent(pkg.id)}`}
        >
          Manage this package
        </a>
      ),
    })
  }

  return sections
}
