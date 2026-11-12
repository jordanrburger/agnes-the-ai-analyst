import { pluralize, pluralWord } from '../../patterns/pluralize'

const COUNT_LINES: [string, (n: number) => string][] = [
  [
    'live_data',
    (n) =>
      `${pluralize(n, 'artifact has', 'artifacts have')} live data. Moving them does not change whose data they read or which version they run.`,
  ],
  [
    'shared_identity_inactive',
    (n) =>
      `${pluralize(n, 'artifact shows', 'artifacts show')} shared data under an account that is inactive or missing. The data stays held until someone with manage rights picks an active backing account in data settings.`,
  ],
  [
    'shared_audience',
    (n) =>
      `${pluralize(n, 'shared-data artifact is', 'shared-data artifacts are')} refused when the backing account does not cover everyone it would reach under the new owner.`,
  ],
  [
    'viewer_author_not_approved',
    (n) =>
      `${pluralize(n, 'artifact holds', 'artifacts hold')} per-reader data until an approved author publishes a new version.`,
  ],
  [
    'workflow',
    (n) =>
      `${pluralize(n, 'workflow')} will be paused and lose ${pluralWord(n, 'its', 'their')} triggers; open approvals and tasks are voided and deputies are removed.`,
  ],
  [
    'expiry_reminder_agent',
    (n) => `The expiry reminder agent is cleared on ${pluralize(n, 'artifact')}.`,
  ],
  [
    'agent_content_grants',
    (n) =>
      `Agent content grants given by the previous owner end on ${pluralize(n, 'artifact')}; the new owner has to grant them again.`,
  ],
  [
    'owner_only_pin',
    (n) =>
      `${pluralize(n, 'Home pin')} will lose ${pluralWord(n, 'its', 'their')} owner-only data.`,
  ],
]

export function warningLines(counts: Record<string, number>): string[] {
  const known = COUNT_LINES.flatMap(([code, line]) => {
    const n = counts[code] ?? 0
    return n > 0 ? [line(n)] : []
  })
  const knownCodes = new Set(COUNT_LINES.map(([code]) => code))
  const other = Object.entries(counts)
    .filter(([code, n]) => !knownCodes.has(code) && n > 0)
    .map(([code, n]) => `${pluralize(n, 'artifact')} raise "${code.replaceAll('_', ' ')}".`)
  return [...known, ...other]
}

export function countWarnings(artifacts: { warnings?: { code: string }[] | null }[]) {
  const counts: Record<string, number> = {}
  for (const artifact of artifacts)
    for (const warning of artifact.warnings ?? [])
      counts[warning.code] = (counts[warning.code] ?? 0) + 1
  return counts
}

export const OUTCOME_WORDS: Record<string, string> = {
  moved: 'Moved',
  already_owned: 'Already owned by the new owner',
  owner_changed: 'Someone else moved it first',
  trashed: 'In the trash',
  forbidden: 'Needs a super admin',
  failed: 'Failed',
  new_owner_inactive: 'The new owner is no longer active',
  not_attempted: 'Not attempted',
}

export function outcomeText(outcome: string, error: Record<string, unknown> | null | undefined) {
  const word = OUTCOME_WORDS[outcome] ?? outcome.replaceAll('_', ' ')
  const message = error && typeof error.message === 'string' ? error.message : ''
  return message && outcome !== 'already_owned' ? `${word}: ${message}` : word
}

export const PRIVATE_TITLE = 'Private artifact'

export const HIDDEN_DETAILS = 'Private artifact — details hidden'

export function artifactTitle(item: {
  id?: string
  artifact_id?: string
  title?: string | null
  title_hidden: boolean
  details_hidden?: boolean
}) {
  if (item.details_hidden) return HIDDEN_DETAILS
  if (item.title_hidden) return PRIVATE_TITLE
  return item.title?.trim() || item.id || item.artifact_id || ''
}

export function personName(person: { email?: string | null; name?: string | null; id: string }) {
  return person.name?.trim() || person.email || person.id
}
