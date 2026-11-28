import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { tableDetailApi } from '../../../features/catalog-table-detail/api'
import {
  asideSections,
  headerFacts,
  KeyGotchas,
  mainSections,
} from '../../../features/catalog-table-detail/sections'
import { headerActions } from '../../../features/catalog-table-detail/HeaderActions'
import { SamplePreviewModal } from '../../../features/catalog-table-detail/SamplePreviewModal'
import type { CatalogTableDetail } from '../../../features/catalog-table-detail/types'
import { brandNames } from '../../../brand'

export const Route = createFileRoute('/catalog/t/$table_id')({
  component: CatalogTableDetailRoute,
})

const ALL_DATA = { href: '/catalog?kind=data', label: 'All data' }

function CatalogTableDetailRoute() {
  const { table_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = tableDetailApi(api)
  const [previewOpen, setPreviewOpen] = useState(false)
  const canChat = bootstrap.user.can_chat === true
  const [search, setSearch] = useState({ tableId: table_id, term: '' })
  const columnSearch = search.tableId === table_id ? search.term : ''
  const setColumnSearch = (term: string) => setSearch({ tableId: table_id, term })
  const brand = brandNames(bootstrap.instance).short

  const query = useQuery({
    queryKey: ['catalog-table-detail', table_id],
    queryFn: () => client.get(table_id),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.display_name || query.data.name} — Table — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<CatalogTableDetail>
      query={query}
      header={(table) => ({
        eyebrow: 'Table',
        kind: 'table',
        facts: headerFacts(table),
        title: table.display_name || table.name,
        subtitle: table.description || undefined,
        back:
          bootstrap.chat_return ??
          (table.parent_packages[0]
            ? {
                href: `/catalog/p/${encodeURIComponent(table.parent_packages[0].slug)}`,
                label: table.parent_packages[0].name,
              }
            : (detailBackFor(bootstrap, `/catalog/t/${table_id}`) ?? ALL_DATA)),
        ...headerActions({
          tableName: table.name,
          brand,
          canChat,
          onPreview: () => setPreviewOpen(true),
        }),
      })}
      variant="showcase"
      notes={(t) => <KeyGotchas table={t} />}
      sections={(t) => mainSections(t, canChat, { term: columnSearch, setTerm: setColumnSearch })}
      aside={asideSections}
      loading="Loading table…"
      failed={<StateView state="failed" message="Failed to load this table." />}
      notFound={<StateView state="not_found" message="This table no longer exists." />}
    >
      {query.data && (
        <SamplePreviewModal
          tableId={query.data.id}
          tableName={query.data.name}
          open={previewOpen}
          onClose={() => setPreviewOpen(false)}
        />
      )}
    </DetailPage>
  )
}
