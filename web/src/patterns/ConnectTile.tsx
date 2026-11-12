import type { ReactNode } from 'react'
import { AppLink } from './AppLink'
import { SignInStatus } from './SignInStatus'
import './LandingPage.css'

export interface CtaTileProps {
  mark: ReactNode
  title: string
  hint?: ReactNode
  href?: string
  onClick?: () => void
  disabled?: boolean
  className?: string
  label?: string
  actions?: ReactNode
}

export function CtaTile({
  mark,
  title,
  hint,
  href,
  onClick,
  disabled,
  className,
  label,
  actions,
}: CtaTileProps) {
  const classes = className ? `cta-tile ${className}` : 'cta-tile'
  const body = (
    <>
      <span className="cta-tile__mark" aria-hidden="true">
        {mark}
      </span>
      <span className="cta-tile__text">
        <span className="cta-tile__title">{title}</span>
        {hint && <span className="cta-tile__hint">{hint}</span>}
      </span>
      {actions && <span className="cta-tile__actions">{actions}</span>}
    </>
  )
  if (href && !actions)
    return (
      <AppLink href={href} className={classes} aria-label={label}>
        {body}
      </AppLink>
    )
  if (onClick && !actions)
    return (
      <button
        type="button"
        className={classes}
        onClick={onClick}
        disabled={disabled}
        aria-label={label}
      >
        {body}
      </button>
    )
  return (
    <div className={classes} data-inert="">
      {body}
    </div>
  )
}

export interface ConnectTileProps {
  logo: ReactNode
  name: string
  value: string
  href?: string
  onClick?: () => void
  expired?: boolean
}

export function ConnectTile({ logo, name, value, href, onClick, expired }: ConnectTileProps) {
  return (
    <CtaTile
      className="connect-tile"
      mark={logo}
      title={expired ? name : `Connect ${name}`}
      href={href}
      onClick={onClick}
      label={expired ? `Reconnect ${name}: sign-in expired` : undefined}
      hint={
        expired ? (
          <span className="cta-tile__status">
            <SignInStatus state="expired" />
            <span aria-hidden="true">·</span>
            <span className="cta-tile__act">Reconnect</span>
          </span>
        ) : (
          value
        )
      }
    />
  )
}
