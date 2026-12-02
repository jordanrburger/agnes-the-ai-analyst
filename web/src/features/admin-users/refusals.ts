import { ApiError, rawDetail } from '../../api/errors'

const REFUSALS: Record<string, string> = {
  link_needs_super_admin:
    'Email is not set up on this server, so only a super admin can create this link. Normally it is emailed to the person.',
  super_admin_required:
    'Only a super admin can do this. The account is protected, or the action is reserved for super admins.',
}

function structuredMessage(error: Error): string | null {
  if (!(error instanceof ApiError)) return null
  const detail = error.detail
  if (typeof detail !== 'object' || detail === null || !('message' in detail)) return null
  return typeof detail.message === 'string' ? detail.message : null
}

export function refusalText(error: Error): string {
  const structured = structuredMessage(error)
  if (structured) return structured
  const code =
    error instanceof ApiError && typeof error.detail === 'string' ? error.detail : error.message
  return REFUSALS[code] ?? error.message
}

export function syncGroupsRefusal(error: Error): string | null {
  if (!(error instanceof ApiError)) return null
  const detail = error.detail
  if (!detail || typeof detail !== 'object') return null
  const { code, message } = detail as { code?: unknown; message?: unknown }
  if (code !== 'owns_groups') return null
  return typeof message === 'string' ? message : 'This account owns owned groups.'
}

export function outsideDomainRefusal(error: unknown): string | null {
  const detail = rawDetail(error)
  if (!detail || typeof detail !== 'object') return null
  const { code, message } = detail as { code?: unknown; message?: unknown }
  if (code !== 'outside_domain_needs_confirmation') return null
  return typeof message === 'string'
    ? message
    : "This address is outside this instance's sign-in domains."
}

export function ownedGroupRefusal(error: unknown): string | null {
  if (!(error instanceof ApiError)) return null
  const detail = error.detail
  if (!detail || typeof detail !== 'object') return null
  const { code, message } = detail as { code?: unknown; message?: unknown }
  if (code !== 'group_owned') return null
  return typeof message === 'string' ? message : 'Another admin owns this group.'
}
