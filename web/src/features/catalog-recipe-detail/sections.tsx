import { useState } from 'react'
import type { DetailSection } from '../../patterns'
import type { RecipeDetail } from './types'

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="rcp-fact">
      <span className="rcp-fact__k">{label}</span>
      <span className="rcp-fact__v">{value}</span>
    </div>
  )
}

function CopySqlButton({ sql }: { sql: string }) {
  const [copied, setCopied] = useState(false)

  return (
    <button
      type="button"
      className="rcp-copy-btn"
      onClick={() => {
        void navigator.clipboard.writeText(sql).then(() => {
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        })
      }}
    >
      {copied ? '✓ Copied' : 'Copy SQL'}
    </button>
  )
}

function RelatedTables({ items }: { items: { href: string; label: string }[] }) {
  return (
    <div className="rcp-related-tables">
      {items.map((item) => (
        <a key={item.href} href={item.href}>
          {item.label}
        </a>
      ))}
    </div>
  )
}

export function mainSections(recipe: RecipeDetail): DetailSection[] {
  return [
    {
      id: 'rcp-sql-section',
      title: 'Query template',
      body: recipe.sql_template ? (
        <>
          <CopySqlButton sql={recipe.sql_template} />
          <pre className="rcp-sql" id="rcp-sql">
            {recipe.sql_template}
          </pre>
        </>
      ) : (
        <p className="rcp-empty">No SQL template authored yet.</p>
      ),
    },
  ]
}

export function asideSections(recipe: RecipeDetail, brand: string): DetailSection[] {
  const sections: DetailSection[] = []

  sections.push({
    id: 'rcp-facts',
    title: '',
    body: (
      <div className="rcp-facts">
        <Fact
          label="Tables"
          value={
            recipe.related_tables.length > 0 ? String(recipe.related_tables.length) : 'None linked'
          }
        />
        <Fact label="SQL template" value={recipe.sql_template ? 'Authored' : 'Not yet authored'} />
      </div>
    ),
  })

  sections.push({
    id: 'rcp-touches-tables',
    title: 'Touches tables',
    body:
      recipe.related_tables.length > 0 ? (
        <RelatedTables
          items={recipe.related_tables.map((t) => ({
            href: `/catalog/t/${encodeURIComponent(t.id)}`,
            label: t.name,
          }))}
        />
      ) : (
        <p className="rcp-empty">No related tables linked.</p>
      ),
  })

  sections.push({
    id: 'rcp-how-to-use',
    title: 'How to use it',
    body: (
      <p className="detail-prose">
        A recipe is a starting point, not a query to run as-is. Copy the SQL, point it at your own
        tables, and ask {brand} to adapt it.
      </p>
    ),
  })

  return sections
}
