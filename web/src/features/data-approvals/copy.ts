const REASONS: Record<string, string> = {
  revoked: 'An admin revoked it',
  ended: 'Its end date passed',
  share_ended: 'The share ended',
  access_removed: 'The share was removed',
  account_changed: 'The live data settings changed',
  account_unavailable: 'The service account is not available',
  owner_changed: 'The artifact has a new owner',
  trashed: 'The artifact was moved to the bin',
  tables_changed: 'The artifact reads a table that was not allowed',
  tables_unknown: 'The tables it reads could not be worked out',
  person_inactive: "The person's account is deactivated",
  replaced: 'A newer approval replaced it',
  artifact_blocked: 'The live data is blocked for everyone',
}

export const reasonText = (reason: string | null | undefined): string =>
  (reason && REASONS[reason]) || 'It no longer holds'

export const personText = (person: { name?: string | null; email?: string | null }): string =>
  person.name || person.email || 'A person'
