import { TooltipProvider } from '@keboola/design'
import type { ReactNode } from 'react'
import { AppLink, formatTimestamp } from '../../patterns'
import { DiagramFigure } from '../../patterns/ProseBlocks'
import { ProseBlock, useScrollToHash } from '../../patterns/ProseView'
import { capabilityChip, plainText, stripHeadingIds } from './blocks'
import {
  BuilderBand,
  CardGrid,
  FeatureCardLink,
  FramedScreenshot,
  Hero,
  Highlight,
  READING_COLUMN,
  ScrollRegion,
  Section,
  TrustCards,
} from './editorial'
import { KindBadge } from './parts'
import type { FeatureCard, FeatureOverview, FeaturePage } from './types'
import { useBrand } from '../../brand'

type PageSection = FeaturePage['sections'][number]
type PageBlock = FeaturePage['intro'][number]

const GROUP_HEADING = /^###\s+(.*?)\s*\{#([\w-]+)\}\s*$/m
const HIDDEN_SECTIONS = new Set(['new'])
const TABLE_SECTIONS = new Set(['which', 'status'])
const HIGHLIGHTS_AFTER = 'which'
const BUILDERS_SLUG = 'technical'

interface CardGroup {
  id: string
  title: string
  cards: FeatureCard[]
}

function cardGroups(section: PageSection): CardGroup[] {
  const groups: CardGroup[] = []
  let heading: { id: string; title: string } | null = null
  for (const block of section.blocks) {
    if (block.type === 'prose') {
      const match = GROUP_HEADING.exec(block.markdown)
      if (match) heading = { id: match[2] ?? '', title: plainText(match[1] ?? '') }
    } else if (block.type === 'capabilities' && heading) {
      groups.push({ ...heading, cards: block.cards })
    }
  }
  return groups
}

function FeatureGroups({ groups }: { groups: CardGroup[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-8">
      {groups.map((group) => (
        <div key={group.id} className="tw:flex tw:flex-col tw:gap-3">
          <h3
            id={group.id}
            className="tw:text-sm tw:font-semibold tw:uppercase tw:tracking-widest tw:text-muted-foreground"
            style={{ scrollMarginTop: 'calc(var(--app-header-height, 0px) + 24px)' }}
          >
            {group.title}
          </h3>
          <CardGrid>
            {group.cards.map((card) => (
              <li key={card.title} className="tw:flex">
                <FeatureCardLink
                  card={card}
                  chip={capabilityChip(card.status, card.maturity, card.availability)}
                />
              </li>
            ))}
          </CardGrid>
        </div>
      ))}
    </div>
  )
}

function BlockView({ block, wide }: { block: PageBlock; wide: boolean }) {
  switch (block.type) {
    case 'prose': {
      const body = <ProseBlock source={stripHeadingIds(block.markdown)} />
      return wide ? (
        <ScrollRegion label="Table">{body}</ScrollRegion>
      ) : (
        <div style={READING_COLUMN}>{body}</div>
      )
    }
    case 'screenshot':
      return (
        <FramedScreenshot
          src={block.src}
          alt={block.alt}
          width={block.width}
          height={block.height}
          caption={block.caption || undefined}
        />
      )
    case 'diagram':
      return (
        <DiagramFigure
          source={block.mermaid}
          title={block.title || undefined}
          caption={block.caption || undefined}
        />
      )
    default:
      return null
  }
}

function SectionView({ section }: { section: PageSection }) {
  if (section.id === 'can-do') {
    return (
      <Section id={section.id} title={section.title}>
        <FeatureGroups groups={cardGroups(section)} />
      </Section>
    )
  }
  const wide = TABLE_SECTIONS.has(section.id)
  return (
    <Section id={section.id} title={section.title}>
      {section.blocks.map((block, index) => (
        <BlockView key={index} block={block} wide={wide} />
      ))}
    </Section>
  )
}

function Highlights({ data }: { data: FeatureOverview }) {
  if (data.highlights.length === 0) return null
  return (
    <Section
      id="highlights"
      title="What's new"
      action={<AppLink href="/features/whats-new">See everything that changed</AppLink>}
    >
      <CardGrid>
        {data.highlights.map((entry) => (
          <li key={entry.id} className="tw:flex">
            <Highlight
              entry={entry}
              kind={<KindBadge kind={entry.kind} />}
              date={formatTimestamp(entry.date, { dateOnly: true })}
            />
          </li>
        ))}
      </CardGrid>
    </Section>
  )
}

function intro(page: FeaturePage): { detail: string | undefined; diagram: PageBlock | undefined } {
  const text = page.intro
    .flatMap((block) => (block.type === 'prose' ? [plainText(block.markdown)] : []))
    .join(' ')
  return {
    detail: text || undefined,
    diagram: page.intro.find((block) => block.type === 'diagram'),
  }
}

export function Landing({ data }: { data: FeatureOverview }) {
  const brand = useBrand()
  const { page } = data
  const { detail, diagram } = intro(page)
  const builders = data.pages.find((entry) => entry.slug === BUILDERS_SLUG)
  const sections = page.sections.filter((section) => !HIDDEN_SECTIONS.has(section.id))
  const anchors = [
    ...sections.map((section) => section.id),
    ...sections.flatMap((section) =>
      section.id === 'can-do' ? cardGroups(section).map((group) => group.id) : [],
    ),
  ].join('|')
  useScrollToHash(anchors)
  const body: ReactNode[] = []
  for (const section of sections) {
    body.push(<SectionView key={section.id} section={section} />)
    if (section.id === HIGHLIGHTS_AFTER) body.push(<Highlights key="highlights" data={data} />)
  }
  if (!sections.some((section) => section.id === HIGHLIGHTS_AFTER)) {
    body.push(<Highlights key="highlights" data={data} />)
  }
  return (
    <TooltipProvider>
      <div className="tw:flex tw:flex-col tw:gap-12 tw:pb-8">
        <Hero
          eyebrow={`${brand.full} features`}
          title={`What ${brand.full} can do`}
          lead={page.header.outcome ? plainText(page.header.outcome) : undefined}
          detail={detail}
        />
        {page.trust_points.length > 0 && <TrustCards points={page.trust_points} />}
        {diagram?.type === 'diagram' && (
          <Section id="where" title={diagram.title || `Where ${brand.full} sits`}>
            <BlockView block={diagram} wide={false} />
          </Section>
        )}
        {body}
        {builders && (
          <BuilderBand
            label="For builders"
            title={builders.title}
            text={builders.outcome ? plainText(builders.outcome) : undefined}
            href={`/features/${builders.slug}`}
            action="Read the technical article"
          />
        )}
        <p className="tw:text-sm tw:text-muted-foreground">
          Step-by-step guides for each task live in the{' '}
          <AppLink href="/documentation">reference documentation</AppLink>.
        </p>
      </div>
    </TooltipProvider>
  )
}
