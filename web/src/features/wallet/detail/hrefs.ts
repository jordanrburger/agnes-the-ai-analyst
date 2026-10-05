export function personHref(id: string): string {
  return `/wallet/allowances/${encodeURIComponent(id)}`
}

export function merchantHref(id: string): string {
  return `/wallet/merchants/${encodeURIComponent(id)}`
}

export function mandateHref(id: string): string {
  return `/wallet/mandates/${encodeURIComponent(id)}`
}

export function purchasesListHref(key: 'user' | 'merchant' | 'mandate', id: string): string {
  return `/wallet/purchases?${new URLSearchParams({ [key]: id }).toString()}`
}
