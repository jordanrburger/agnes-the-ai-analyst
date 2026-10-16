import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import {
  DetailPage,
  IndexBody,
  IndexCardLink,
  StateView,
  formatTimestamp,
  type DetailSection,
} from '../../patterns'
import { ProseBlock, ProseDocument } from '../../patterns/ProseView'
import { agnesFeaturesApi } from '../../features/agnes-features/api'
import { blockOf, plainText } from '../../features/agnes-features/blocks'
import { CardChip, kindLabel } from '../../features/agnes-features/parts'
import type {
  FeatureCard,
  FeatureNewsEntry,
  FeatureOverview,
  FeaturePage,
} from '../../features/agnes-features/types'

export const Route = createFileRoute('/features/')({
  component: FeaturesOverviewRoute,
})

const SKIPPED_SECTIONS = new Set(['new'])
const GROUP_HEADING = /^###\s+(.*?)\s*\{#([\w-]+)\}\s*$/m
const CARD_COLUMNS = [{ id: 'title', header: 'Feature', cell: (card: FeatureCard) => card.title }]

function featureCard(card: FeatureCard) {
  return (
    <IndexCardLink
      href={card.href ?? '/features'}
      title={card.title}
      description={plainText(card.text)}
      detail={<CardChip card={card} />}
    />
  )
}

function CardGrid({ cards, label }: { cards: FeatureCard[]; label: string }) {
  return (
    <IndexBody<FeatureCard>
      columns={CARD_COLUMNS}
      rows={cards}
      rowKey={(card) => card.title}
      state="ready"
      view="cards"
      card={featureCard}
      messages={{ loading: label, empty: label }}
    />
  )
}

function groupSections(section: FeaturePage['sections'][number]): DetailSection[] {
  const sections: DetailSection[] = []
  let heading: { title: string; id: string } | null = null
  for (const block of section.blocks) {
    if (block.type === 'prose') {
      const match = GROUP_HEADING.exec(block.markdown)
      if (match) heading = { title: plainText(match[1] ?? ''), id: match[2] ?? '' }
    } else if (block.type === 'capabilities' && heading) {
      sections.push({
        id: heading.id,
        title: heading.title,
        body: <CardGrid cards={block.cards} label={heading.title} />,
      })
    }
  }
  return sections
}

function highlightCard(entry: FeatureNewsEntry) {
  return (
    <IndexCardLink
      href={entry.href}
      title={entry.title}
      description={plainText(entry.summary)}
      detail={`${kindLabel(entry.kind)} · ${formatTimestamp(entry.date, { dateOnly: true })}`}
    />
  )
}

function trustSource(page: FeaturePage): string {
  return page.trust_points
    .map(
      (point) =>
        `- **${point.title}.** ${point.text}${
          point.href && point.link_label ? ` [${point.link_label}](${point.href})` : ''
        }`,
    )
    .join('\n')
}

function overviewSections(data: FeatureOverview): DetailSection[] {
  const page = data.page
  const sections: DetailSection[] = []
  if (page.trust_points.length > 0) {
    sections.push({
      id: 'trust',
      title: 'Why Agnes',
      frame: false,
      body: <ProseBlock source={trustSource(page)} />,
    })
  }
  for (const section of page.sections) {
    if (SKIPPED_SECTIONS.has(section.id)) continue
    if (section.id === 'can-do') {
      sections.push(...groupSections(section))
      continue
    }
    sections.push({
      id: section.id,
      title: section.title,
      body: <ProseDocument blocks={section.blocks.map(blockOf)} />,
    })
  }
  if (data.highlights.length > 0) {
    sections.push({
      id: 'highlights',
      title: "What's new",
      body: (
        <IndexBody<FeatureNewsEntry>
          columns={[{ id: 'title', header: 'Change', cell: (entry) => entry.title }]}
          rows={data.highlights}
          rowKey={(entry) => entry.id}
          state="ready"
          view="cards"
          card={highlightCard}
          messages={{ loading: 'Loading highlights…', empty: 'No highlights yet.' }}
        />
      ),
      footer: <a href="/features/whats-new">See everything that changed</a>,
    })
  }
  sections.push({
    id: 'reference',
    title: 'Reference documentation',
    frame: false,
    body: (
      <p>
        Step-by-step guides for each task live in the{' '}
        <a href="/documentation">reference documentation</a>.
      </p>
    ),
  })
  return sections
}

function FeaturesOverviewRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => agnesFeaturesApi(api), [api])
  const overview = useQuery({
    queryKey: ['agnes-features', 'overview'],
    queryFn: () => client.overview(),
  })

  useEffect(() => {
    document.title = `Agnes features — ${bootstrap.instance.brand}`
  }, [bootstrap.instance.brand])

  return (
    <DetailPage<FeatureOverview>
      wide
      query={overview}
      header={(data) => ({
        eyebrow: 'Agnes features',
        title: 'What Agnes can do',
        subtitle: data.page.header.outcome ? plainText(data.page.header.outcome) : undefined,
      })}
      sections={overviewSections}
      loading="Loading Agnes features…"
      failed={<StateView state="failed" message="Failed to load Agnes features." />}
      notFound={<StateView state="not_found" message="Agnes features are not available." />}
    />
  )
}
