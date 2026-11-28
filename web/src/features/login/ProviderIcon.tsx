import { KeyRoundIcon, MailIcon, ShieldCheckIcon } from '@keboola/design/icons'
import type { CSSProperties, ReactNode } from 'react'
import { GoogleIcon } from './GoogleIcon'

const LOGO_PLATE: CSSProperties = {
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  width: 24,
  height: 24,
  borderRadius: 'var(--ds-radius-pill)',
  background: 'var(--ds-logo-plate-light)',
}

function LogoPlate({ children }: { children: ReactNode }) {
  return <span style={LOGO_PLATE}>{children}</span>
}

function MicrosoftIcon({ size }: { size: number }) {
  return (
    <svg className="tw:shrink-0" viewBox="0 0 24 24" width={size} height={size} aria-hidden="true">
      <path fill="#F25022" d="M2 2h9.5v9.5H2z" />
      <path fill="#7FBA00" d="M12.5 2H22v9.5h-9.5z" />
      <path fill="#00A4EF" d="M2 12.5h9.5V22H2z" />
      <path fill="#FFB900" d="M12.5 12.5H22V22h-9.5z" />
    </svg>
  )
}

export function ProviderIcon({ name, onAccent }: { name: string; onAccent: boolean }) {
  if (name === 'google') {
    return onAccent ? (
      <LogoPlate>
        <GoogleIcon size={16} />
      </LogoPlate>
    ) : (
      <GoogleIcon size={18} />
    )
  }
  if (name === 'microsoft') {
    return onAccent ? (
      <LogoPlate>
        <MicrosoftIcon size={14} />
      </LogoPlate>
    ) : (
      <MicrosoftIcon size={16} />
    )
  }
  if (name === 'password') return <KeyRoundIcon className="tw:size-4" aria-hidden="true" />
  if (name === 'email') return <MailIcon className="tw:size-4" aria-hidden="true" />
  if (name === 'sso') return <ShieldCheckIcon className="tw:size-4" aria-hidden="true" />
  return null
}
