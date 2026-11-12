import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import {
  AppLink,
  DetailPage,
  Note,
  StateView,
  UrlTabs,
  type DetailSection,
} from '../../../patterns'
import {
  contentSystemPageApi,
  howToUse,
  type ContentSystemPage,
} from '../../../features/content-system-detail/model'
import {
  Guide,
  GuideMeta,
  Showcase,
  WorkedExample,
} from '../../../features/content-system-detail/parts'
import { stateAction } from '../../../patterns/IndexBody'
import { ProseBlock } from '../../../patterns/ProseView'

export const Route = createFileRoute('/artifacts/content-systems/$')({
  component: ContentSystemRoute,
})

function guideSections(page: ContentSystemPage): DetailSection[] {
  const sections: DetailSection[] = [
    { id: 'guide', title: 'Guide', meta: <GuideMeta page={page} />, body: <Guide page={page} /> },
  ]
  if (page.builtin && page.showcase) {
    sections.push({ id: 'showcase', title: 'Showcase', body: <Showcase page={page} /> })
  }
  return sections
}

function ContentSystemRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { _splat: ref = '' } = Route.useParams()
  const client = useMemo(() => contentSystemPageApi(api), [api])
  const query = useQuery({
    queryKey: ['content-system-page', ref],
    queryFn: () => client.page(ref),
  })
  const title = query.data?.title

  useEffect(() => {
    document.title = `${title ?? 'Content system'} — Content systems — ${bootstrap.instance.name || 'AI Harness'}`
  }, [title, bootstrap.instance.name])

  return (
    <DetailPage<ContentSystemPage>
      query={query}
      header={(page) => ({
        eyebrow: page.content_kind === 'style' ? 'Writing style' : 'Document type',
        title: page.title,
        subtitle: typeof page.payload.purpose === 'string' ? page.payload.purpose : undefined,
        back: { href: page.back_href, label: 'Content systems' },
      })}
      notes={(page) => (
        <>
          <Note tone="neutral">
            <ProseBlock source={howToUse(page)} />
          </Note>
          {page.latest_ref && page.latest_link && (
            <Note tone="neutral">
              This is an older version. The worked example belongs to the latest version,{' '}
              <AppLink href={`/artifacts/content-systems/${page.latest_link}`}>
                {page.latest_ref}
              </AppLink>
              .
            </Note>
          )}
        </>
      )}
      sections={(page) => (page.example ? [] : guideSections(page))}
      loading="Loading content system…"
      notFound={<StateView state="not_found" message="Content system not found." />}
      failed={
        <StateView
          state="failed"
          message="Failed to load the content system."
          action={stateAction('failed', undefined, undefined, () => void query.refetch())}
        />
      }
    >
      {query.data?.example && (
        <UrlTabs
          label="Content system views"
          source={{ param: 'tab' }}
          defaultTab="example"
          tabs={[
            {
              id: 'example',
              title: 'Worked example',
              content: <WorkedExample page={query.data} />,
            },
            { id: 'guide', title: 'Guide', content: <GuideTab page={query.data} /> },
          ]}
        />
      )}
    </DetailPage>
  )
}

function GuideTab({ page }: { page: ContentSystemPage }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <GuideMeta page={page} />
      <Guide page={page} />
    </div>
  )
}
