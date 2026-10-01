import { Button } from '@keboola/design'
import { useState } from 'react'
import { FactList, type DetailSection } from '../../patterns'
import type { RecipeDetail } from './types'

function CopySqlButton({ sql }: { sql: string }) {
  const [copied, setCopied] = useState(false)

  return (
    <Button
      type="button"
      variant="outline"
      onClick={() => {
        void navigator.clipboard.writeText(sql).then(() => {
          setCopied(true)
          setTimeout(() => setCopied(false), 1500)
        })
      }}
    >
      {copied ? '✓ Copied' : 'Copy SQL'}
    </Button>
  )
}

function RelatedTables({ items }: { items: { href: string; label: string }[] }) {
  return (
    <ul>
      {items.map((item) => (
        <li key={item.href}>
          <a href={item.href}>{item.label}</a>
        </li>
      ))}
    </ul>
  )
}

export function mainSections(recipe: RecipeDetail): DetailSection[] {
  return [
    {
      id: 'rcp-sql-section',
      title: 'Query template',
      actions: recipe.sql_template ? <CopySqlButton sql={recipe.sql_template} /> : undefined,
      body: recipe.sql_template ? (
        <pre id="rcp-sql">{recipe.sql_template}</pre>
      ) : (
        <p>No SQL template authored yet.</p>
      ),
    },
  ]
}

export function asideSections(recipe: RecipeDetail, brand: string): DetailSection[] {
  return [
    {
      id: 'rcp-facts',
      title: '',
      body: (
        <FactList
          facts={[
            {
              label: 'Tables',
              value:
                recipe.related_tables.length > 0
                  ? String(recipe.related_tables.length)
                  : 'None linked',
            },
            {
              label: 'SQL template',
              value: recipe.sql_template ? 'Authored' : 'Not yet authored',
            },
          ]}
        />
      ),
    },
    {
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
          <p>No related tables linked.</p>
        ),
    },
    {
      id: 'rcp-how-to-use',
      title: 'How to use it',
      body: (
        <p>
          A recipe is a starting point, not a query to run as-is. Copy the SQL, point it at your own
          tables, and ask {brand} to adapt it.
        </p>
      ),
    },
  ]
}
