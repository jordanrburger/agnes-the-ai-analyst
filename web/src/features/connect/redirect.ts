export function connectTarget(hash: string, tool: string | undefined): string | null {
  const bare = hash.replace(/^#/, '')
  const chosen = bare === 'cli' ? 'cli' : tool
  if (bare !== 'connect' && bare !== 'cli' && tool === undefined) return null
  return chosen ? `/connect?tool=${encodeURIComponent(chosen)}` : '/connect'
}

export function connectGate(switches: { connect_page?: boolean } | undefined): string | null {
  return switches?.connect_page === true ? null : '/home#connect'
}
