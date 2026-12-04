import { CollapsiblePanel, TooltipProvider } from '@keboola/design'
import { ArrowLeftIcon, ArrowRightIcon } from '@keboola/design/icons'
import { Link } from '@tanstack/react-router'
import { useMemo, type ReactNode } from 'react'
import { AppLink, Note, useNarrow } from '../../patterns'
import {
  docBlockNode,
  placeBlocks,
  useScrollToHash,
  type PlacedBlock,
} from '../../patterns/ProseView'
import { capabilityChip, pageBlocks, plainText } from './blocks'
import {
  BuilderBand,
  CARD_LINK,
  FramedScreenshot,
  Hero,
  READING_COLUMN,
  StatusChip,
} from './editorial'
import type { FeaturePage } from './types'
import { useBrand } from '../../brand'

interface BlockGroup {
  key: string
  entries: PlacedBlock[]
}

const TOC_WIDTH = '13rem'

function groupBySection(placed: PlacedBlock[]): BlockGroup[] {
  const groups: BlockGroup[] = []
  for (const entry of placed) {
    const startsSection = entry.block.kind === 'prose' && Boolean(entry.block.id)
    const last = groups[groups.length - 1]
    if (startsSection || !last) {
      groups.push({ key: `${groups.length}`, entries: [entry] })
    } else {
      last.entries.push(entry)
    }
  }
  return groups
}

function EntryView({ entry }: { entry: PlacedBlock }) {
  const { block } = entry
  switch (block.kind) {
    case 'prose':
      return <div style={READING_COLUMN}>{docBlockNode(entry)}</div>
    case 'screenshot':
      return (
        <FramedScreenshot
          src={block.src}
          alt={block.alt}
          width={block.width}
          height={block.height}
          caption={block.caption}
        />
      )
    case 'divider':
      return <BuilderBand label={block.label} />
    default:
      return <>{docBlockNode(entry)}</>
  }
}

function Toc({ page }: { page: FeaturePage }) {
  return (
    <nav aria-label="On this page" className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:text-xs tw:font-semibold tw:uppercase tw:tracking-widest tw:text-muted-foreground">
        On this page
      </p>
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:border-l tw:border-border tw:p-0">
        {page.sections.map((section) => (
          <li key={section.id}>
            <Link
              to="."
              hash={section.id}
              className="tw:block tw:py-1 tw:pl-3 tw:text-sm tw:text-muted-foreground tw:no-underline tw:hover:text-foreground"
            >
              {section.title}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  )
}

function PagerLink({
  slug,
  title,
  direction,
}: {
  slug: string
  title: string
  direction: 'previous' | 'next'
}) {
  const next = direction === 'next'
  return (
    <AppLink
      href={`/features/${slug}`}
      className={`${CARD_LINK} ${next ? 'tw:items-end tw:text-right' : ''}`}
    >
      <span className="tw:inline-flex tw:items-center tw:gap-1 tw:text-xs tw:font-semibold tw:uppercase tw:tracking-widest tw:text-muted-foreground">
        {!next && <ArrowLeftIcon aria-hidden className="tw:size-4" />}
        {next ? 'Next' : 'Previous'}
        {next && <ArrowRightIcon aria-hidden className="tw:size-4" />}
      </span>
      <span className="tw:text-base tw:font-semibold">{title}</span>
    </AppLink>
  )
}

function Pager({ page }: { page: FeaturePage }) {
  const brand = useBrand()
  if (!page.previous && !page.next) return null
  return (
    <nav
      aria-label={`More ${brand.full} features`}
      className="tw:flex tw:flex-wrap tw:justify-between tw:gap-4"
    >
      {page.previous ? (
        <PagerLink direction="previous" slug={page.previous.slug} title={page.previous.title} />
      ) : (
        <span />
      )}
      {page.next && <PagerLink direction="next" slug={page.next.slug} title={page.next.title} />}
    </nav>
  )
}

function Body({ groups }: { groups: BlockGroup[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-8 tw:min-w-0">
      {groups.map((group) => (
        <section key={group.key} className="tw:flex tw:flex-col tw:gap-4">
          {group.entries.map((entry, index) => (
            <EntryView key={index} entry={entry} />
          ))}
        </section>
      ))}
    </div>
  )
}

function Frame({
  narrow,
  toc,
  children,
}: {
  narrow: boolean
  toc: ReactNode
  children: ReactNode
}) {
  if (narrow) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-6">
        <CollapsiblePanel header="On this page">{toc}</CollapsiblePanel>
        {children}
      </div>
    )
  }
  return (
    <div
      className="tw:items-start tw:gap-12"
      style={{ display: 'grid', gridTemplateColumns: `${TOC_WIDTH} minmax(0, 1fr)` }}
    >
      <div className="tw:sticky" style={{ top: 'calc(var(--app-header-height, 0px) + 24px)' }}>
        {toc}
      </div>
      {children}
    </div>
  )
}

export function Article({ page }: { page: FeaturePage }) {
  const brand = useBrand()
  const narrow = useNarrow('(max-width: 1023px)')
  const { header } = page
  const { groups, anchor } = useMemo(() => {
    const { placed, outline } = placeBlocks(pageBlocks(page))
    return {
      groups: groupBySection(placed),
      anchor: outline.map((entry) => entry.id).join('|'),
    }
  }, [page])
  useScrollToHash(anchor)
  const chip = capabilityChip(header.status, header.maturity, header.availability)
  return (
    <TooltipProvider>
      <div className="tw:flex tw:flex-col tw:gap-8 tw:pb-8">
        <div className="tw:flex tw:flex-col tw:gap-4">
          <AppLink
            href="/features"
            className="tw:inline-flex tw:items-center tw:gap-1 tw:self-start tw:text-sm tw:font-medium"
          >
            <ArrowLeftIcon aria-hidden className="tw:size-4" />
            All features
          </AppLink>
          <Hero
            eyebrow={
              header.location
                ? `${brand.full} features · ${header.location}`
                : `${brand.full} features`
            }
            title={header.title}
            lead={header.outcome ? plainText(header.outcome) : undefined}
            meta={chip ? <StatusChip chip={chip} /> : undefined}
          />
          {header.requires && <Note tone="neutral">Requires: {plainText(header.requires)}</Note>}
        </div>
        <Frame narrow={narrow} toc={<Toc page={page} />}>
          <Body groups={groups} />
        </Frame>
        <Pager page={page} />
      </div>
    </TooltipProvider>
  )
}
