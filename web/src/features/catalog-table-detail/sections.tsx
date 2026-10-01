import type { DetailSection } from '../../patterns'
import { dateOnly, formatBytes, formatRows } from './format'
import type { CatalogTableDetail } from './types'

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="td-fact">
      <span className="td-fact__k">{label}</span>
      <span className="td-fact__v">{value}</span>
    </div>
  )
}

function RelatedLinks({ items }: { items: { href: string; label: string }[] }) {
  return (
    <div className="td-pairs">
      {items.map((item) => (
        <a key={item.href} href={item.href}>
          {item.label}
        </a>
      ))}
    </div>
  )
}

export function mainSections(table: CatalogTableDetail, canChat: boolean): DetailSection[] {
  const sections: DetailSection[] = []

  if (table.columns.length > 0) {
    sections.push({
      id: 'td-columns',
      title: 'Columns',
      body: (
        <table className="td-columns">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Nullable</th>
            </tr>
          </thead>
          <tbody>
            {table.columns.map((c, i) => (
              <tr key={c.name ?? i}>
                <td>
                  <code>{c.name}</code>
                  {c.masked && (
                    <span className="td-masked-badge" title="masked by an access policy">
                      masked
                    </span>
                  )}
                </td>
                <td className="td-type">{c.type || '—'}</td>
                <td className="td-null">{c.nullable ? 'nullable' : 'not null'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ),
    })
  }

  if (table.things_to_know) {
    sections.push({
      id: 'td-things-to-know',
      title: 'Good to know',
      body: <div className="detail-prose">{table.things_to_know}</div>,
    })
  }

  if (table.sample_questions.length > 0) {
    sections.push({
      id: 'td-sample-questions',
      title: 'Example questions you can ask',
      body: (
        <ul className={canChat ? 'detail-questions' : 'detail-questions detail-questions--static'}>
          {table.sample_questions.map((q, i) => (
            <li key={i}>
              {canChat ? (
                <a className="detail-question" href={`/chat?q=${encodeURIComponent(q)}`}>
                  <span className="detail-question__title">{q}</span>
                  <span className="detail-question__cta" aria-hidden="true">
                    Start
                  </span>
                </a>
              ) : (
                <span className="detail-question">
                  <span className="detail-question__title">{q}</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      ),
    })
  }

  return sections
}

export function asideSections(table: CatalogTableDetail): DetailSection[] {
  const sections: DetailSection[] = []

  const rowsDisplay = formatRows(table.rows)
  const sizeDisplay = formatBytes(table.size_bytes)
  const lastSync = dateOnly(table.last_sync)

  sections.push({
    id: 'td-glance',
    title: 'At a glance',
    body: (
      <div className="td-facts">
        <Fact label="Identifier" value={table.id} />
        <Fact label="Query mode" value={table.query_mode} />
        {rowsDisplay && <Fact label="Rows" value={rowsDisplay} />}
        {sizeDisplay && <Fact label="Size" value={sizeDisplay} />}
        {lastSync && <Fact label="Last sync" value={lastSync} />}
      </div>
    ),
  })

  if (table.parent_packages.length > 0) {
    sections.push({
      id: 'td-belongs-to',
      title: 'Belongs to',
      body: (
        <RelatedLinks
          items={table.parent_packages.map((p) => ({
            href: `/catalog/p/${encodeURIComponent(p.slug)}`,
            label: p.name,
          }))}
        />
      ),
    })
  }

  if (table.pairs_well_with.length > 0) {
    sections.push({
      id: 'td-pairs-well-with',
      title: 'Pairs well with',
      body: (
        <RelatedLinks
          items={table.pairs_well_with.map((p) => ({
            href: `/catalog/t/${encodeURIComponent(p.id)}`,
            label: p.name,
          }))}
        />
      ),
    })
  }

  return sections
}
