import type { ConnectPhase, ErrorLink } from './connectReducer'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const withoutTrailingDot = (text: string) => text.replace(/[.\s]+$/, '')

export const SERVER_CONFIG_LINK: ErrorLink = {
  label: 'Open Instance settings',
  href: '/admin/server-config',
}

export const UNKNOWN_ERROR = 'unknown error'
export const GENERIC_FAILURE = 'Something went wrong.'
export const TOKEN_REQUIRED = 'Enter a token to continue.'
export const PICK_A_GROUP = 'Pick at least one group, or skip for now.'
export const GRANT_FAILED = 'Could not grant access.'
export const MANUAL_CLIENT_REQUIRED =
  'Client ID, authorization endpoint and token endpoint are required.'
export const MANUAL_CLIENT_FAILED = 'Could not save the OAuth client.'

export const NO_TOOLS_REPORTED = [
  "It didn't report any tools, so there is nothing to turn on yet.",
  'The source is kept. Open it later if the server starts offering tools.',
]

export const NO_TOOLS_SELECTED = [
  'No tools are turned on yet, so nobody can use it.',
  'Open the source to turn tools on whenever you are ready.',
]

export const connectedTitle = (name: string) => `${name} connected`

export const setUpNotice = (name: string) =>
  `${name} is set up. Each person connects their own account.`

export const nameTaken = (name: string, alternative: string) =>
  `A source named "${name}" already exists. Press Connect to add this one as "${alternative}" instead, or open the existing one from the list to check whether it's the same connection.`

export const oauthClientFailed = (name: string, reason: string) =>
  `${name}'s OAuth client could not be created: ${withoutTrailingDot(reason)}. Press Set up sign-in to retry, or Remove and close to delete the incomplete source.`

export function connectionTestFailed(reason: string, bearer: boolean): string {
  const retry = bearer
    ? 'Check the token and press Connect to try again'
    : 'Press Connect to try again'
  return `The connection test failed: ${withoutTrailingDot(reason)}. ${retry}, or Remove and close to delete the incomplete source.`
}

export const registering = (current: number, total: number) => `Registering ${current} of ${total}…`

export const allToolsReserved = (skipped: string[], brand: string) =>
  `None of the selected tools could be registered: ${skipped.join(', ')} use names ${brand} reserves for its own tools.`

export const registrationStopped = (registered: number, total: number, reason: string) =>
  `Registered ${registered} of ${total} tools, then it failed: ${withoutTrailingDot(reason)}. Press Continue to try the rest.`

export function grantedLines(
  registered: number,
  groups: number,
  adminOnly: number,
  skipped: string[],
  brand: string,
): string[] {
  const lines = [
    `${pluralize(registered, 'tool')} registered and shared with ${pluralize(groups, 'group')}.`,
  ]
  if (adminOnly > 0) {
    lines.push(
      `${pluralize(adminOnly, 'write tool')} ${pluralWord(adminOnly, 'stays', 'stay')} admin-only until you allow ${pluralWord(adminOnly, 'it', 'them')} one by one from the source's page.`,
    )
  }
  if (skipped.length > 0) {
    lines.push(
      `${skipped.join(', ')} ${pluralWord(skipped.length, 'was', 'were')} not registered because ${brand} reserves ${pluralWord(skipped.length, 'that name', 'those names')}.`,
    )
  }
  return lines
}

export const grantSkippedLines = (registered: number, name: string) => [
  `${pluralize(registered, 'tool')} registered, but no group can use ${name} yet.`,
  "Open the source to give a group access when you're ready.",
]

export const setupCancelled = (name: string) =>
  `${name} setup was cancelled and the incomplete source removed.`

export const removeFailed = (name: string, reason: string) =>
  `Couldn't remove the incomplete ${name} source: ${reason}. It's still in the list.`

export type NoticeKind = 'success' | 'warning' | 'error'

export function unfinishedNotice(phase: ConnectPhase): { text: string; kind: NoticeKind } | null {
  if (phase.kind === 'curation') {
    return {
      text: `${phase.entry.name} was added with no tools turned on. Open it from the list to choose tools.`,
      kind: 'warning',
    }
  }
  if (phase.kind === 'grant') {
    return {
      text: `${phase.entry.name} is connected, but no group can use it yet. Open it from the list to give access.`,
      kind: 'warning',
    }
  }
  if (phase.kind === 'oauth-done') return { text: setUpNotice(phase.entry.name), kind: 'success' }
  if (phase.kind === 'form' || phase.kind === 'oauth-manual') {
    return {
      text: `${phase.entry.name} was added but can't connect yet. Open it from the list to finish setting it up, or remove it.`,
      kind: 'warning',
    }
  }
  return null
}
