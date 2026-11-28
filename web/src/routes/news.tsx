import { AppLink } from '../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { ProseHtml, ProseView } from '../patterns/ProseView'
import { StateView } from '../patterns/StateView'
import { LoadFailed } from '../patterns/LoadFailed'
import { newsApi, newsMeta, type PublishedNews } from '../features/news/api'

export const Route = createFileRoute('/news')({
  component: NewsRoute,
})

function NewsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => newsApi(api), [api])
  const news = useQuery({ queryKey: ['news'], queryFn: () => client.published(), retry: false })

  useEffect(() => {
    document.title = `News — ${bootstrap.instance.name || 'AI Harness'}`
  }, [bootstrap.instance.name])

  return (
    <ProseView<PublishedNews>
      query={news}
      title="News"
      header={(item) => ({ title: 'News', subtitle: newsMeta(item) })}
      notes={(item) => (item.intro ? <ProseHtml html={item.intro} /> : null)}
      html={(item) => item.content}
      loading="Loading news…"
      failed={<LoadFailed what="the news" query={news} />}
      notFound={
        <StateView
          state="empty"
          message={
            bootstrap.user.is_admin ? (
              <>
                No news yet. An admin hasn't published a news update on this instance yet. Head to{' '}
                <AppLink href="/admin/news">/admin/news</AppLink> to write the first one.
              </>
            ) : (
              "No news yet. An admin hasn't published a news update on this instance yet. Check back soon."
            )
          }
        />
      }
    />
  )
}
