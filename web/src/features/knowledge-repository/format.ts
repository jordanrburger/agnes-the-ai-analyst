import { formatTimestamp } from '../../patterns'
import { currentBrand } from '../../brand'
import type { SharePrincipal, ShareRead, ShareStop } from './api'

export function principalName(principal: SharePrincipal): string {
  const name = principal.name ?? principal.email ?? principal.principal
  if (principal.kind === 'group') return `${name} (group)`
  return name
}

export function principalText(principal: SharePrincipal): string {
  if (principal.kind === 'group') {
    const members = (principal.members ?? []).map((m) => m.name || m.email)
    const who = members.length > 0 ? members.join(', ') : 'nobody else'
    return `${principal.name ?? principal.principal} (${who})`
  }
  return principal.known
    ? principalName(principal)
    : `${principalName(principal)} (no account here)`
}

export function stopText(stop: ShareStop, principals: SharePrincipal[]): string {
  const who = stop.principal
    ? principalName(
        principals.find((p) => p.principal === stop.principal) ?? {
          principal: stop.principal,
          kind: 'other',
          known: false,
        },
      )
    : 'everyone'
  const brandOnly = `in ${currentBrand().full} only`
  const vault: Record<ShareStop['write_back'], string> = {
    pending: 'being written to your vault',
    written: 'written to your vault',
    not_mirrored: brandOnly,
    not_requested: brandOnly,
    skipped: brandOnly,
  }
  return `Stopped for ${who} (${vault[stop.write_back]})`
}

export function stoppedFor(
  principal: string | null | undefined,
  principals: SharePrincipal[],
): string {
  if (!principal) return 'everyone'
  const found = principals.find((p) => p.principal === principal)
  return found ? principalName(found) : principal
}

export function readHow(read: ShareRead): string {
  return read.how === 'read' ? 'Read' : 'Shown in search'
}

export function clearedText(stop: ShareStop, principals: SharePrincipal[]): string {
  const when = stop.cleared_at ? formatTimestamp(stop.cleared_at) : ''
  return `Stop for ${stoppedFor(stop.principal, principals)} cleared ${when}`.trim()
}
