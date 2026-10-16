import { Badge } from '@keboola/design'
import { ArrowRightIcon } from '@keboola/design/icons'
import type { CSSProperties, ReactNode } from 'react'
import { AppLink, ExpandableImage } from '../../patterns'
import type { CapabilityStatus } from '../../patterns/ProseBlocks'
import { plainText } from './blocks'
import { iconForHref, trustIcon, type FeatureIcon } from './icons'
import { TONE_COLOR } from './parts'
import type { FeatureCard, FeatureNewsEntry, FeaturePage } from './types'

const SCROLL_MARGIN: CSSProperties = {
  scrollMarginTop: 'calc(var(--app-header-height, 0px) + 24px)',
}
const AUTO_FILL = (min: string, mode: 'auto-fill' | 'auto-fit' = 'auto-fill'): CSSProperties => ({
  display: 'grid',
  gridTemplateColumns: `repeat(${mode}, minmax(min(${min}, 100%), 1fr))`,
})
const HERO_TITLE: CSSProperties = {
  fontSize: 'clamp(2rem, 4.4vw, 3.25rem)',
  maxWidth: '20ch',
  textWrap: 'balance',
}
const READING: CSSProperties = { maxWidth: '760px' }
const LEAD: CSSProperties = { maxWidth: '46ch', textWrap: 'pretty' }
export const CARD_LINK =
  'tw:flex tw:flex-col tw:gap-3 tw:rounded-xl tw:border tw:border-border tw:bg-card tw:p-5 tw:text-foreground tw:no-underline tw:transition-colors tw:hover:border-primary tw:hover:bg-muted/50 tw:focus-visible:ring-2 tw:focus-visible:ring-ring'

export function iconTile(Icon: FeatureIcon) {
  return (
    <span className="tw:flex tw:size-10 tw:shrink-0 tw:items-center tw:justify-center tw:rounded-lg tw:bg-primary/10 tw:text-primary">
      <Icon aria-hidden className="tw:size-5" />
    </span>
  )
}

export function StatusChip({ chip }: { chip: CapabilityStatus }) {
  return (
    <Badge variant="pill" color={TONE_COLOR[chip.tone]}>
      {chip.label}
    </Badge>
  )
}

export function Hero({
  eyebrow,
  title,
  lead,
  detail,
  meta,
}: {
  eyebrow: string
  title: string
  lead?: string
  detail?: string
  meta?: ReactNode
}) {
  return (
    <header className="tw:flex tw:flex-col tw:gap-4 tw:rounded-2xl tw:bg-primary/10 tw:p-8">
      <p className="tw:text-sm tw:font-semibold tw:uppercase tw:tracking-widest tw:text-primary">
        {eyebrow}
      </p>
      <h1
        className="tw:font-bold tw:leading-tight tw:tracking-tight tw:text-foreground"
        style={HERO_TITLE}
      >
        {title}
      </h1>
      {lead && (
        <p className="tw:text-xl tw:leading-relaxed tw:text-foreground" style={LEAD}>
          {lead}
        </p>
      )}
      {detail && (
        <p className="tw:text-base tw:text-muted-foreground" style={READING}>
          {detail}
        </p>
      )}
      {meta && <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">{meta}</div>}
    </header>
  )
}

export function Section({
  id,
  title,
  action,
  children,
}: {
  id?: string
  title: string
  action?: ReactNode
  children: ReactNode
}) {
  return (
    <section
      className="tw:flex tw:flex-col tw:gap-4"
      aria-labelledby={id ? `${id}-title` : undefined}
    >
      <div className="tw:flex tw:flex-wrap tw:items-baseline tw:justify-between tw:gap-x-4 tw:gap-y-1">
        <h2
          id={id ? `${id}-title` : undefined}
          className="tw:text-2xl tw:font-bold tw:tracking-tight tw:text-foreground"
          style={SCROLL_MARGIN}
        >
          {title}
        </h2>
        {action}
      </div>
      {children}
    </section>
  )
}

export function ScrollRegion({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="tw:overflow-x-auto" tabIndex={0} role="group" aria-label={label}>
      {children}
    </div>
  )
}

export function TrustCards({ points }: { points: FeaturePage['trust_points'] }) {
  return (
    <ul className="tw:list-none tw:gap-4 tw:p-0" style={AUTO_FILL('15rem', 'auto-fit')}>
      {points.map((point, index) => (
        <li
          key={point.title}
          className="tw:flex tw:flex-col tw:gap-2 tw:rounded-xl tw:border tw:border-border tw:bg-card tw:p-5"
        >
          <div className="tw:flex tw:items-start tw:justify-between tw:gap-3">
            <h3 className="tw:text-lg tw:font-semibold tw:text-foreground">{point.title}</h3>
            {iconTile(trustIcon(index))}
          </div>
          <p className="tw:text-sm tw:text-muted-foreground">{point.text}</p>
          {point.href && point.link_label && (
            <AppLink href={point.href} className="tw:mt-auto tw:pt-1 tw:text-sm tw:font-medium">
              {point.link_label}
            </AppLink>
          )}
        </li>
      ))}
    </ul>
  )
}

export function FeatureCardLink({
  card,
  chip,
}: {
  card: FeatureCard
  chip: CapabilityStatus | undefined
}) {
  const href = card.href ?? '/features'
  return (
    <AppLink href={href} className={CARD_LINK}>
      <span className="tw:flex tw:items-start tw:justify-between tw:gap-3">
        <span className="tw:text-lg tw:font-semibold tw:leading-tight">{card.title}</span>
        {iconTile(iconForHref(href))}
      </span>
      <span className="tw:text-sm tw:text-muted-foreground">{plainText(card.text)}</span>
      {chip && (
        <span className="tw:mt-auto tw:pt-1">
          <StatusChip chip={chip} />
        </span>
      )}
    </AppLink>
  )
}

export function CardGrid({ children, min = '17rem' }: { children: ReactNode; min?: string }) {
  return (
    <ul className="tw:list-none tw:gap-4 tw:p-0" style={AUTO_FILL(min)}>
      {children}
    </ul>
  )
}

export function Highlight({
  entry,
  kind,
  date,
}: {
  entry: FeatureNewsEntry
  kind: ReactNode
  date: string
}) {
  return (
    <AppLink href={entry.href} className={CARD_LINK}>
      <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm tw:text-muted-foreground">
        {kind}
        <span>{date}</span>
      </span>
      <span className="tw:text-lg tw:font-semibold tw:leading-tight">{entry.title}</span>
      <span className="tw:text-sm tw:text-muted-foreground">{plainText(entry.summary)}</span>
    </AppLink>
  )
}

export function BuilderBand({
  label,
  title,
  text,
  href,
  action,
}: {
  label: string
  title?: string
  text?: string
  href?: string
  action?: string
}) {
  return (
    <aside
      className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-4 tw:rounded-2xl tw:bg-muted/50 tw:p-6"
      aria-label={label}
    >
      <div className="tw:flex tw:flex-col tw:gap-1" style={READING}>
        <p className="tw:text-xs tw:font-semibold tw:uppercase tw:tracking-widest tw:text-muted-foreground">
          {label}
        </p>
        {title && <p className="tw:text-lg tw:font-semibold tw:text-foreground">{title}</p>}
        {text && <p className="tw:text-sm tw:text-muted-foreground">{text}</p>}
      </div>
      {href && action && (
        <AppLink href={href} className="tw:inline-flex tw:items-center tw:gap-1 tw:font-medium">
          {action}
          <ArrowRightIcon aria-hidden className="tw:size-4" />
        </AppLink>
      )}
    </aside>
  )
}

const WINDOW_DOTS = [0, 1, 2]

export function FramedScreenshot({
  src,
  alt,
  width,
  height,
  caption,
}: {
  src: string
  alt: string
  width?: number
  height?: number
  caption?: string
}) {
  return (
    <figure className="tw:m-0 tw:flex tw:flex-col tw:gap-2" style={{ maxWidth: '960px' }}>
      <div className="tw:flex tw:flex-col tw:overflow-hidden tw:rounded-xl tw:border tw:border-border tw:bg-card tw:shadow-md">
        <div
          className="tw:flex tw:items-center tw:gap-1.5 tw:border-b tw:border-border tw:bg-muted/50 tw:px-3 tw:py-2"
          aria-hidden
        >
          {WINDOW_DOTS.map((dot) => (
            <span
              key={dot}
              className="tw:size-2.5 tw:rounded-full tw:bg-muted-foreground tw:opacity-40"
            />
          ))}
        </div>
        <ExpandableImage
          src={src}
          alt={alt}
          width={width}
          height={height}
          loading="lazy"
          className="tw:block tw:h-auto tw:max-w-full"
        />
      </div>
      {caption && (
        <figcaption className="tw:text-sm tw:text-muted-foreground">{caption}</figcaption>
      )}
    </figure>
  )
}

export const READING_COLUMN = READING
