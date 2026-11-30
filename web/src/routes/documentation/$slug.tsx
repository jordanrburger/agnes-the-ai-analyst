import { AppLink } from '../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { ProseView } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
import { LoadFailed } from '../../patterns/LoadFailed'
import { documentationApi } from '../../features/documentation/api'
import { pageNav } from '../../features/documentation/pageNav'
import type { DocumentationPage } from '../../features/documentation/types'

export const Route = createFileRoute('/documentation/$slug')({
  component: DocumentationPageRoute,
})

function DocumentationPageRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => documentationApi(api), [api])
  const page = useQuery({
    queryKey: ['documentation-page', slug],
    queryFn: () => client.page(slug),
  })
  const siblings = useQuery({ queryKey: ['documentation', ''], queryFn: () => client.list() })
  const brandShort = bootstrap.instance.brand_short ?? bootstrap.instance.brand

  useEffect(() => {
    if (page.data) document.title = `${page.data.title} — ${bootstrap.instance.brand} documentation`
  }, [page.data, bootstrap.instance.brand])

  return (
    <ProseView<DocumentationPage>
      query={page}
      header={(doc) => ({
        eyebrow: `Documentation · ${doc.section}`,
        title: doc.title,
        subtitle: doc.summary,
        back: { href: '/documentation', label: 'All documentation' },
      })}
      source={(doc) => doc.markdown}
      toc={false}
      nav={(doc) => pageNav(siblings.data?.pages ?? [], doc.slug)}
      footer={() => (
        <>
          Can't find what you need? Ask {brandShort} in <AppLink href="/chat">chat</AppLink> — it
          reads this documentation too — or{' '}
          <AppLink href="/documentation">search all pages</AppLink>.
        </>
      )}
      loading="Loading documentation…"
      failed={<LoadFailed what="this page" query={page} />}
      notFound={
        <StateView
          state="not_found"
          message="Documentation page not found."
          action={<AppLink href="/documentation">Browse documentation</AppLink>}
        />
      }
    />
  )
}
