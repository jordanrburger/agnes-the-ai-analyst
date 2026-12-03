import { Tooltip, TooltipProvider } from '@keboola/design'
import { OctagonAlertIcon, TriangleAlertIcon, UserRoundIcon } from '@keboola/design/icons'
import { Children, useId, type MouseEvent, type ReactNode } from 'react'
import { AgentAvatar } from './AgentAvatar'
import { KindGlyph, type KindGlyphName } from './KindGlyph'
import { LogoOrMonogram } from './LogoOrMonogram'

export type ResourceKind =
  | 'data'
  | 'table'
  | 'collection'
  | 'skill'
  | 'plugin'
  | 'connection'
  | 'memory'
  | 'metric'
  | 'app'
  | 'agent'
  | 'recipe'
  | 'group'

export type ResourceState = 'ok' | 'warning' | 'broken' | 'pending'

export interface ResourceChipLogo {
  src?: string | null
  seed?: string
}

export interface ResourceChipProps {
  kind: ResourceKind
  name: string
  glyph?: KindGlyphName
  actsAs?: string
  href?: string
  logo?: ResourceChipLogo
  avatarSeed?: string
  state?: ResourceState
  stateLabel?: string
  fixHref?: string
  onFix?: () => void
  size?: 'sm' | 'md'
  neutral?: boolean
  title?: string
  download?: boolean
  onClick?: (event: MouseEvent<HTMLAnchorElement>) => void
}

export interface ResourceChipMoreProps {
  count: number
  onClick?: () => void
  href?: string
  expanded?: boolean
  size?: 'sm' | 'md'
}

export interface ResourceGroupProps {
  label: string
  icon?: ReactNode
  bare?: boolean
  children: ReactNode
}

const GLYPH: Record<ResourceKind, KindGlyphName> = {
  data: 'data',
  table: 'table',
  collection: 'collection',
  skill: 'skill',
  plugin: 'plugins',
  connection: 'connection',
  memory: 'memory',
  metric: 'metric',
  app: 'app',
  agent: 'agent',
  recipe: 'recipe',
  group: 'group',
}

const UNTINTED = new Set<ResourceKind>(['group'])

const TINTED = new Set<KindGlyphName>(
  Object.entries(GLYPH)
    .filter(([kind]) => !UNTINTED.has(kind as ResourceKind))
    .map(([, glyph]) => glyph)
    .concat('library', 'recipe', 'page'),
)

const GLYPH_SIZE = { sm: 14, md: 16 } as const

function Mark({
  kind,
  glyph,
  name,
  logo,
  avatarSeed,
  state,
  size,
  neutral,
}: Pick<ResourceChipProps, 'kind' | 'glyph' | 'name' | 'logo' | 'avatarSeed' | 'state'> & {
  size: 'sm' | 'md'
  neutral: boolean
}) {
  const px = GLYPH_SIZE[size]
  if (state === 'warning') return <TriangleAlertIcon aria-hidden size={px} />
  if (state === 'broken') return <OctagonAlertIcon aria-hidden size={px} />
  if (avatarSeed) return <AgentAvatar seed={avatarSeed} size={px + 2} />
  if (logo) return <LogoOrMonogram name={name} src={logo.src} seed={logo.seed} size={px + 2} />
  const shape = glyph ?? GLYPH[kind]
  const color = neutral
    ? 'var(--ds-text-muted)'
    : UNTINTED.has(kind) && !glyph
      ? 'var(--ds-text-secondary)'
      : !glyph
        ? `var(--ds-kind-${kind}-mark, var(--ds-kind-${kind}))`
        : TINTED.has(glyph)
          ? `var(--ds-kind-${glyph}-mark, var(--ds-kind-${glyph}))`
          : 'var(--ds-text-secondary)'
  return (
    <span className="resource-chip__glyph" style={{ width: px, height: px, color }}>
      <KindGlyph kind={shape} />
    </span>
  )
}

const fixClick = (onFix: () => void) => (event: MouseEvent<HTMLAnchorElement>) => {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  onFix()
}

function ResourceChipBase({
  kind,
  name,
  glyph,
  actsAs,
  href,
  logo,
  avatarSeed,
  state = 'ok',
  stateLabel,
  fixHref,
  onFix,
  size = 'md',
  neutral = false,
  title,
  download,
  onClick,
}: ResourceChipProps) {
  const target = actsAs
    ? undefined
    : (state === 'warning' || state === 'broken') && fixHref
      ? fixHref
      : href
  const px = GLYPH_SIZE[size]
  const body = (
    <>
      <Mark
        kind={kind}
        glyph={glyph}
        name={name}
        logo={logo}
        avatarSeed={avatarSeed}
        state={state}
        size={size}
        neutral={neutral && state === 'ok'}
      />
      <span className="resource-chip__name" title={title || stateLabel ? undefined : name}>
        {name}
      </span>
      {actsAs ? (
        <>
          <span className="resource-chip__as" aria-hidden="true">
            <UserRoundIcon aria-hidden size={px - 2} />
            as {actsAs}
          </span>
          <span className="tw:sr-only">{`, uses ${actsAs}’${actsAs.endsWith('s') ? '' : 's'} account`}</span>
        </>
      ) : null}
      {stateLabel ? <span className="tw:sr-only">{`: ${stateLabel}`}</span> : null}
    </>
  )
  const common = {
    className: 'resource-chip',
    'data-size': size,
    'data-state': state,
    'data-kind': kind,
    title,
  }
  const chip = target ? (
    <a
      {...common}
      href={target}
      download={download && target === href ? name : undefined}
      onClick={target === href ? onClick : onFix ? fixClick(onFix) : undefined}
    >
      {body}
    </a>
  ) : (
    <span {...common} tabIndex={stateLabel ? 0 : undefined}>
      {body}
    </span>
  )
  if (!stateLabel) return chip
  return (
    <TooltipProvider>
      <Tooltip
        tooltip={
          <>
            <span className="tw:block tw:font-semibold">{name}</span>
            {stateLabel}
          </>
        }
        triggerAsChild
      >
        {chip}
      </Tooltip>
    </TooltipProvider>
  )
}

function ResourceChipMore({ count, onClick, href, expanded, size = 'md' }: ResourceChipMoreProps) {
  const label = expanded ? 'Show fewer' : `+${count} more`
  if (href && !onClick) {
    return (
      <a className="resource-chip resource-chip--more" data-size={size} href={href}>
        {label}
      </a>
    )
  }
  return (
    <button
      type="button"
      className="resource-chip resource-chip--more"
      data-size={size}
      aria-expanded={expanded ?? false}
      onClick={onClick}
    >
      {label}
    </button>
  )
}

export const ResourceChip = Object.assign(ResourceChipBase, { More: ResourceChipMore })

export function ResourceGroup({ label, icon, bare, children }: ResourceGroupProps) {
  const id = useId()
  if (bare)
    return (
      <div className="resource-group">
        <ul className="resource-group__chips" aria-label={label}>
          {Children.map(children, (child) => (child ? <li>{child}</li> : null))}
        </ul>
      </div>
    )
  return (
    <div className="resource-group">
      <div className="resource-group__row">
        <span className="resource-group__label" id={id}>
          {icon ? (
            <span className="resource-group__icon" aria-hidden="true">
              {icon}
            </span>
          ) : null}
          {label}
        </span>
        <ul className="resource-group__chips" aria-labelledby={id}>
          {Children.map(children, (child) => (child ? <li>{child}</li> : null))}
        </ul>
      </div>
    </div>
  )
}
