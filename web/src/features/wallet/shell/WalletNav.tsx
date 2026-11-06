import { AppLink } from '../../../patterns/AppLink'
import { WALLET_SECTIONS, type WalletSection } from './nav'

const LINK = 'tw:rounded-md tw:px-3 tw:py-1.5 tw:no-underline'
const CURRENT = {
  background: 'var(--ds-primary-light)',
  color: 'var(--ds-text-primary)',
  fontWeight: 600,
}
const OTHER = { color: 'var(--ds-text-secondary)' }

export function WalletNav({ current }: { current: WalletSection }) {
  return (
    <nav aria-label="Wallet sections" className="tw:mb-4 tw:flex tw:flex-wrap tw:gap-1">
      {WALLET_SECTIONS.map((s) => {
        const active = s.id === current
        return (
          <AppLink
            key={s.id}
            href={s.path}
            className={LINK}
            style={active ? CURRENT : OTHER}
            aria-current={active ? 'page' : undefined}
          >
            {s.label}
          </AppLink>
        )
      })}
    </nav>
  )
}
