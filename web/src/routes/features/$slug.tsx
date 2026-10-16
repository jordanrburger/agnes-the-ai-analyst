import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import { Note } from '../../patterns/Note'
import { ProseView, type ProseNav } from '../../patterns/ProseView'
import { StateView } from '../../patterns/StateView'
import { agnesFeaturesApi } from '../../features/agnes-features/api'
import { capabilityChip, pageBlocks, plainText } from '../../features/agnes-features/blocks'
import { TONE_COLOR } from '../../features/agnes-features/parts'
import type { FeaturePage, FeaturePageSummary } from '../../features/agnes-features/types'

export const Route = createFileRoute('/features/$slug')({
  component: FeaturePageRoute,
})

function navOf(pages: FeaturePageSummary[], current: string): ProseNav {
  const item = (slug: string, label: string) => ({
    href: `/features/${slug}`,
    label,
    current: slug === current,
  })
  return {
    label: 'Agnes features',
    groups: [
      {
        heading: 'Features',
        items: [
          { href: '/features', label: 'Overview' },
          ...pages.filter((p) => p.slug !== 'technical').map((p) => item(p.slug, p.title)),
        ],
      },
      {
        heading: 'For builders',
        items: pages.filter((p) => p.slug === 'technical').map((p) => item(p.slug, p.title)),
      },
      { items: [{ href: '/features/whats-new', label: "What's new" }] },
    ],
  }
}

function PageFooter({ page }: { page: FeaturePage }) {
  return (
    <nav aria-label="More Agnes features" className="tw:flex tw:justify-between tw:gap-4">
      {page.previous ? (
        <a href={`/features/${page.previous.slug}`}>← {page.previous.title}</a>
      ) : (
        <span />
      )}
      {page.next ? <a href={`/features/${page.next.slug}`}>{page.next.title} →</a> : <span />}
    </nav>
  )
}

function FeaturePageRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => agnesFeaturesApi(api), [api])
  const page = useQuery({
    queryKey: ['agnes-features', 'page', slug],
    queryFn: () => client.page(slug),
  })
  const overview = useQuery({
    queryKey: ['agnes-features', 'overview'],
    queryFn: () => client.overview(),
  })

  useEffect(() => {
    if (page.data) document.title = `${page.data.header.title} — ${bootstrap.instance.brand}`
  }, [page.data, bootstrap.instance.brand])

  return (
    <ProseView<FeaturePage>
      query={page}
      header={(doc) => {
        const chip = capabilityChip(doc.header.status, doc.header.maturity, doc.header.availability)
        return {
          eyebrow: doc.header.location
            ? `Agnes features · ${doc.header.location}`
            : 'Agnes features',
          title: doc.header.title,
          subtitle: doc.header.outcome ? plainText(doc.header.outcome) : undefined,
          back: { href: '/features', label: 'All features' },
          status: chip ? { label: chip.label, color: TONE_COLOR[chip.tone] } : undefined,
        }
      }}
      blocks={pageBlocks}
      toc
      nav={(doc) => navOf(overview.data?.pages ?? [], doc.slug)}
      notes={(doc) =>
        doc.header.requires ? (
          <Note tone="neutral">Requires: {plainText(doc.header.requires)}</Note>
        ) : null
      }
      footer={(doc) => <PageFooter page={doc} />}
      loading="Loading this page…"
      failed={<StateView state="failed" message="Failed to load this page." />}
      notFound={
        <StateView
          state="not_found"
          message="Feature page not found."
          action={<a href="/features">All features</a>}
        />
      }
    />
  )
}
