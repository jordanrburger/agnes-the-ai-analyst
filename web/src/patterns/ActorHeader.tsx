import type { ReactNode } from 'react'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { usePaneTitleTag } from './PaneHost'
import { StatusMark } from './StatusMark'
import type { StatusTone } from './statusWords'

export interface ActorHeaderProps {
  face: ReactNode
  glow?: boolean
  name: string
  status?: { label?: string; tone: StatusTone }
  meta?: string[]
  secondaryAction?: ReactNode
  primaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
}

export function ActorHeader({
  face,
  glow = false,
  name,
  status,
  meta = [],
  secondaryAction,
  primaryAction,
  menu,
  menuLabel,
}: ActorHeaderProps) {
  const TitleTag = usePaneTitleTag()
  const hasActions = secondaryAction || primaryAction || (menu && menu.length > 0)
  const parts: ReactNode[] = [
    ...(status ? [<StatusMark key="status" tone={status.tone} label={status.label} />] : []),
    ...meta,
  ]
  return (
    <header className="actor-header">
      <span className="actor-header__face" data-glow={glow || undefined} aria-hidden>
        {face}
      </span>
      <div className="actor-header__text">
        <TitleTag className="actor-header__name">{name}</TitleTag>
        {parts.length > 0 ? (
          <p className="actor-header__meta">
            <span className="actor-header__parts">
              {parts.map((part, i) => (
                <span key={i} className="actor-header__part">
                  {i > 0 ? (
                    <span className="actor-header__dot" aria-hidden>
                      {' · '}
                    </span>
                  ) : null}
                  {part}
                </span>
              ))}
            </span>
          </p>
        ) : null}
      </div>
      {hasActions ? (
        <div className="actor-header__actions">
          {secondaryAction}
          {primaryAction}
          {menu && menu.length > 0 ? (
            <OverflowMenu
              label={menuLabel ?? `More actions for ${name}`}
              items={menu}
              variant="invisible"
            />
          ) : null}
        </div>
      ) : null}
    </header>
  )
}
