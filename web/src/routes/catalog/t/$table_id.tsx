import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { tableDetailApi } from '../../../features/catalog-table-detail/api'
import { asideSections, mainSections } from '../../../features/catalog-table-detail/sections'
import { SamplePreviewModal } from '../../../features/catalog-table-detail/SamplePreviewModal'
import type { CatalogTableDetail } from '../../../features/catalog-table-detail/types'

export const Route = createFileRoute('/catalog/t/$table_id')({
  component: CatalogTableDetailRoute,
})

function CatalogTableDetailRoute() {
  const { table_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = tableDetailApi(api)
  const [previewOpen, setPreviewOpen] = useState(false)
  const canChat = bootstrap.user.can_chat === true

  const query = useQuery({
    queryKey: ['catalog-table-detail', table_id],
    queryFn: () => client.get(table_id),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.name} — Table — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<CatalogTableDetail>
      query={query}
      header={(table) => ({
        title: table.name,
        subtitle: table.description || undefined,
        back: table.parent_packages[0]
          ? {
              href: `/catalog/p/${encodeURIComponent(table.parent_packages[0].slug)}`,
              label: table.parent_packages[0].name,
            }
          : { href: '/catalog?kind=data', label: 'All data' },
        actions: (
          <>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setPreviewOpen(true)}
            >
              Preview data
            </button>
            {canChat && (
              <a
                className="detail-ask"
                href={`/chat?q=${encodeURIComponent(`Show me a sample of the ${table.name} table and what I can query from it.`)}`}
              >
                Ask Agnes
              </a>
            )}
          </>
        ),
      })}
      sections={(t) => mainSections(t, canChat)}
      aside={asideSections}
      loading={<StateView state="loading" message="Loading table…" />}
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
