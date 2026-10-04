const NETWORK_LABELS: Record<string, string> = {
  base: 'Base',
  'base-sepolia': 'Base Sepolia',
}

export function networkLabel(network: string): string {
  return NETWORK_LABELS[network] ?? network
}

const EXPLORERS: Record<string, string> = {
  base: 'https://basescan.org',
  'base-sepolia': 'https://sepolia.basescan.org',
}

export function txExplorerUrl(network: string, txHash: string): string | null {
  const base = EXPLORERS[network]
  return base ? `${base}/tx/${txHash}` : null
}

export function isWalletHref(href: string | null | undefined): href is string {
  return typeof href === 'string' && /^\/wallet(?:[/?#]|$)/.test(href)
}
