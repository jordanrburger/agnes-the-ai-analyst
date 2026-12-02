export const DELETED_USER_LABEL = 'Deleted user'

type PersonIdentity = {
  id?: string | null
  name?: string | null
  email?: string | null
  deleted?: boolean
}

export function personLabel({ id, name, email, deleted }: PersonIdentity): string {
  if (deleted) return DELETED_USER_LABEL
  return name || email || (id ? DELETED_USER_LABEL : '—')
}
