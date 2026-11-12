import { Tooltip, TooltipProvider } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { FactStrip, type StripFact } from './FactStrip'
import { KindTile, type KindTileProps } from './KindTile'
import { hueFor, monogram, monogramInk } from './LogoOrMonogram'
import { useLogoPlate } from './logoPlate'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { initialsAvatarsOn, PersonAvatar } from './PersonAvatar'
import { usePaneHost, usePaneTitleTag } from './PaneHost'
import { SignInStatus } from './SignInStatus'
import { StatusMark } from './StatusMark'
import { type SignInState, type StatusTone } from './statusWords'

export interface PageHeaderMedia {
  name: string
  src?: string | null
  seed?: string
  shape?: 'cover' | 'avatar' | 'logo'
  node?: ReactNode
}

export interface PageHeaderProps {
  eyebrow?: string
  title: string
  /** The record count beside a list title, e.g. "244" or "12 of 244". */
  count?: ReactNode
  /** One icon button after the title that explains the page in a dialog, never a link out. */
  help?: ReactNode
  subtitle?: ReactNode // JSX, never an HTML string
  back?: { href: string; label: string }
  crumbs?: { href: string; label: string }[]
  /** @deprecated Free-form actions. Use secondaryAction, primaryAction and menu; frozen by header-actions-guard.test.ts. */
  actions?: ReactNode
  media?: PageHeaderMedia
  badges?: ReactNode
  tags?: ReactNode
  kind?: KindTileProps['kind']
  mark?: ReactNode
  facts?: PageHeaderFact[]
  status?: PageHeaderStatus
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
}

export type PageHeaderStatus =
  | { label: string; tone: StatusTone; hint?: ReactNode; glyph?: boolean }
  | { signIn: SignInState; hint?: ReactNode }

export type PageHeaderFact = StripFact

function StatusBadge(status: PageHeaderStatus) {
  const badge =
    'signIn' in status ? (
      <SignInStatus state={status.signIn} />
    ) : (
      <StatusMark tone={status.tone} label={status.label} glyph={status.glyph} />
    )
  const { hint } = status
  if (!hint) return badge
  return (
    <TooltipProvider>
      <Tooltip tooltip={hint} placement="bottom">
        <span tabIndex={0} className="page-header__status">
          {badge}
        </span>
      </Tooltip>
    </TooltipProvider>
  )
}

function HeaderMedia({ name, src, seed, shape = 'cover', node }: PageHeaderMedia) {
  const [failed, setFailed] = useState(false)
  const { plate, onLoad } = useLogoPlate(shape === 'logo' ? src : null)
  if (node) {
    return (
      <span className="page-header__media" data-media="node" aria-hidden>
        {node}
      </span>
    )
  }
  if (src && !failed) {
    return (
      <span
        className="page-header__media"
        data-media="image"
        data-shape={shape}
        data-logo-plate={plate ?? undefined}
        aria-hidden
      >
        <img src={src} alt="" onLoad={onLoad} onError={() => setFailed(true)} />
      </span>
    )
  }
  if (shape === 'avatar' && initialsAvatarsOn()) {
    return (
      <span className="page-header__media" data-media="avatar" data-shape={shape} aria-hidden>
        <PersonAvatar
          aria-hidden
          user={{ name, email: seed?.includes('@') ? seed : undefined }}
          size={48}
        />
      </span>
    )
  }
  const hue = hueFor(seed || name)
  return (
    <span
      className="page-header__media"
      data-media="monogram"
      data-shape={shape}
      aria-hidden
      style={{ background: `var(--ds-kind-${hue}-soft)`, color: monogramInk(hue) }}
    >
      {monogram(name)}
    </span>
  )
}

const backTrail = (back: PageHeaderProps['back'], crumbs: PageHeaderProps['crumbs']): ReactNode => {
  if (!back) return null
  const link = (
    <a className="page-header__back" href={back.href}>
      <span aria-hidden="true">←</span> {back.label}
    </a>
  )
  if (!crumbs || crumbs.length === 0) return link
  return (
    <nav className="page-header__trail" aria-label="Breadcrumb">
      {link}
      {crumbs.map((crumb) => (
        <span key={crumb.href} className="page-header__crumb">
          <span aria-hidden="true">/</span>
          <a href={crumb.href}>{crumb.label}</a>
        </span>
      ))}
    </nav>
  )
}

/** The shared page-header markup every Jinja page already renders — see
    app/web/static/style-custom.css `.page-header` family. `back`, when given,
    is a plain link placed above the title, not a new class; its arrow is
    decoration (`aria-hidden`), so the link's name is the label alone. */
export function PageHeader({
  eyebrow,
  title,
  count,
  help,
  subtitle,
  back,
  crumbs,
  actions,
  media,
  badges,
  tags,
  kind,
  mark,
  facts,
  status,
  primaryAction,
  secondaryAction,
  menu,
  menuLabel,
}: PageHeaderProps) {
  const host = usePaneHost()
  const TitleTag = usePaneTitleTag()
  const slotted = secondaryAction || primaryAction || (menu && menu.length > 0)
  const actionNodes =
    actions || slotted ? (
      <>
        {actions}
        {secondaryAction}
        {primaryAction}
        {menu && <OverflowMenu label={menuLabel ?? `More actions for ${title}`} items={menu} />}
      </>
    ) : null
  if (host)
    return actionNodes ? (
      <div
        className="page-header__actions"
        data-pane-actions
        style={{ justifyContent: 'flex-end' }}
      >
        {actionNodes}
      </div>
    ) : null
  const allBadges =
    badges || status ? (
      <>
        {status && <StatusBadge {...status} />}
        {badges}
      </>
    ) : null
  const heading = (
    <TitleTag className="page-header__title">
      {title}
      {count !== undefined && count !== null && (
        <>
          <span className="tw:sr-only">, </span>
          <span className="page-header__count">{count}</span>
        </>
      )}
    </TitleTag>
  )
  const text = (
    <>
      {eyebrow && <div className="page-header__eyebrow">{eyebrow}</div>}
      {allBadges || help ? (
        <div className="page-header__title-row">
          {heading}
          {help}
          {allBadges && <span className="page-header__badges">{allBadges}</span>}
        </div>
      ) : (
        heading
      )}
      {subtitle && (
        <p
          className={
            typeof subtitle === 'string'
              ? 'page-header__subtitle page-header__subtitle--text'
              : 'page-header__subtitle'
          }
          title={typeof subtitle === 'string' ? subtitle : undefined}
        >
          {subtitle}
        </p>
      )}
      {tags && <div className="page-header__tags">{tags}</div>}
    </>
  )
  if ((kind || mark) && !media) {
    return (
      <section className="page-header page-header--plain page-header--entity">
        {backTrail(back, crumbs)}
        <div className="page-header__card">
          <div className="page-header__head">
            {mark ?? (kind ? <KindTile kind={kind} size={40} /> : null)}
            <div className="page-header__text">
              {eyebrow && <div className="page-header__eyebrow">{eyebrow}</div>}
              {allBadges || help ? (
                <div className="page-header__title-row">
                  {heading}
                  {help}
                  {allBadges && <span className="page-header__badges">{allBadges}</span>}
                </div>
              ) : (
                heading
              )}
            </div>
            {subtitle && <p className="page-header__subtitle">{subtitle}</p>}
            {tags && <div className="page-header__tags">{tags}</div>}
            {actionNodes && <div className="page-header__actions">{actionNodes}</div>}
          </div>
        </div>
        {facts && facts.length > 1 && <FactStrip facts={facts} label="At a glance" />}
      </section>
    )
  }
  return (
    <section
      className={`page-header page-header--plain${actionNodes ? ' page-header--with-actions' : ''}`}
    >
      <div className="page-header__main">
        {backTrail(back, crumbs)}
        {media ? (
          <div className="page-header__identity">
            <HeaderMedia key={media.src ?? ''} {...media} />
            <div className="page-header__text">{text}</div>
          </div>
        ) : (
          text
        )}
      </div>
      {actionNodes && <div className="page-header__actions">{actionNodes}</div>}
      {facts && facts.length > 1 && (
        <div className="page-header__facts">
          <FactStrip facts={facts} label="At a glance" />
        </div>
      )}
    </section>
  )
}
