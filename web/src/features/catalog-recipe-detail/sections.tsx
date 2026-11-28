import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import { ArrowRightIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CodeBlock,
  KindTile,
  RelatedList,
  SidePanel,
  type DetailSection,
  type PageHeaderFact,
  formatExact,
  formatTimestamp,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { LoadFailed } from '../../patterns/LoadFailed'
import { TableDocs } from '../catalog-common/TableDocs'
import { tableDetailApi } from '../catalog-table-detail/api'
import type { RecipeDetail, RecipeRelatedTable } from './types'

function tableHref(id: string) {
  return `/catalog/t/${encodeURIComponent(id)}`
}

function RecipeTables({
  tables,
  api,
  canChat,
}: {
  tables: RecipeRelatedTable[]
  api: ApiClient
  canChat: boolean
}) {
  const [open, setOpen] = useState<RecipeRelatedTable | null>(null)
  const detail = useQuery({
    queryKey: ['catalog-table-detail', open?.id],
    queryFn: () => tableDetailApi(api).get(open!.id),
    enabled: open !== null,
  })
  return (
    <>
      <RelatedList
        label="Tables this recipe uses"
        variant="chips"
        limit={8}
        items={tables.map((t) => ({ href: tableHref(t.id), label: t.name, kind: 'table' }))}
        onSelect={(item) => setOpen(tables.find((t) => tableHref(t.id) === item.href) ?? null)}
      />
      <SidePanel
        open={open !== null}
        onOpenChange={(next) => !next && setOpen(null)}
        title={open?.name ?? ''}
        subtitle={detail.data?.description ?? undefined}
        lead={<KindTile kind="table" size={40} />}
        footer={
          open && (
            <Button asChild variant="secondary">
              <AppLink href={tableHref(open.id)}>
                Open table page
                <ArrowRightIcon className="tw:size-4" aria-hidden="true" />
              </AppLink>
            </Button>
          )
        }
      >
        {detail.isPending ? (
          <StateView state="loading" message="Loading table…" />
        ) : detail.data ? (
          <TableDocs table={detail.data} canChat={canChat} />
        ) : (
          <LoadFailed what="this table" query={detail} />
        )}
      </SidePanel>
    </>
  )
}

export function recipeFacts(recipe: RecipeDetail): PageHeaderFact[] {
  return [
    ...(recipe.updated_at
      ? [
          {
            label: 'Updated',
            value: formatTimestamp(recipe.updated_at),
            hint: formatExact(recipe.updated_at),
          },
        ]
      : []),
    ...(recipe.owner ? [{ label: 'Owner', value: recipe.owner }] : []),
  ]
}

function loneFactLine(recipe: RecipeDetail): string | undefined {
  const facts = recipeFacts(recipe)
  const fact = facts[0]
  if (facts.length !== 1 || !fact) return undefined
  const value = String(fact.value)
  return fact.label === 'Owner' ? `By ${value}` : `Updated ${value.toLowerCase()}`
}

export function mainSections(
  recipe: RecipeDetail,
  brand: string,
  canChat: boolean,
  api: ApiClient,
): DetailSection[] {
  return [
    {
      id: 'rcp-sql-section',
      frame: false,
      title: 'Query template',
      meta: loneFactLine(recipe),
      footer: !recipe.sql_template ? undefined : canChat ? (
        <>
          A recipe is a starting point, not a query to run as-is. Copy the SQL, adjust the date
          range and filters to your question, or ask {brand} to adapt it.
        </>
      ) : (
        <>
          A recipe is a starting point, not a query to run as-is. Copy the SQL and adjust the date
          range and filters to your question.
        </>
      ),
      body: (
        <div className="tw:flex tw:flex-col tw:gap-4">
          {recipe.related_tables.length > 0 && (
            <RecipeTables tables={recipe.related_tables} api={api} canChat={canChat} />
          )}
          {recipe.sql_template ? (
            <CodeBlock id="rcp-sql" code={recipe.sql_template} label="SQL template" />
          ) : (
            <StateView
              state="empty"
              message={`This recipe has no SQL yet, so there is nothing to copy or adapt. ${
                recipe.owner ? `${recipe.owner} adds it` : 'An admin adds it'
              } when the recipe is ready.`}
            />
          )}
        </div>
      ),
    },
  ]
}
