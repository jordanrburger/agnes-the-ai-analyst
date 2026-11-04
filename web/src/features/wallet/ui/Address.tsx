import { AppLink } from '../../../patterns/AppLink'
import { CopyButton } from './CopyButton'

const EXPLORERS: Record<string, string> = {
  base: 'https://basescan.org',
  'base-sepolia': 'https://sepolia.basescan.org',
}

export function shortAddress(value: string): string {
  return value.length > 12 ? `${value.slice(0, 6)}…${value.slice(-4)}` : value
}

export function addressExplorerUrl(
  value: string,
  network: string | null | undefined,
): string | null {
  const base = network ? EXPLORERS[network] : undefined
  return base ? `${base}/address/${value}` : null
}

export interface AddressProps {
  value: string
  network?: string | null
}

export function Address({ value, network }: AddressProps) {
  const href = addressExplorerUrl(value, network)
  return (
    <span className="tw:inline-flex tw:items-center tw:gap-2">
      <code title={value}>{shortAddress(value)}</code>
      <CopyButton value={value} label="Copy address" text="Copy" />
      {href && (
        <AppLink href={href} target="_blank" rel="noopener noreferrer">
          View on explorer
        </AppLink>
      )}
    </span>
  )
}
