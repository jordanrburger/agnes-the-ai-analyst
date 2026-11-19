import type { ConnectPhase, ErrorLink } from './connectReducer'
import { pluralize } from '../../patterns/pluralize'

const withoutTrailingDot = (text: string) => text.replace(/[.\s]+$/, '')

export const SERVER_CONFIG_LINK: ErrorLink = {
  label: 'Open Instance settings',
  href: '/admin/server-config',
}

export const UNKNOWN_ERROR = 'unknown error'
export const GENERIC_FAILURE = 'Something went wrong.'
export const TOKEN_REQUIRED = 'Enter a token to continue.'
export const PICK_A_GROUP = 'Pick at least one group, or finish later.'
export const ENABLE_FAILED = 'Could not enable it.'
export const MANUAL_CLIENT_REQUIRED =
  'Client ID, authorization endpoint and token endpoint are required.'
export const MANUAL_CLIENT_FAILED = 'Could not save the OAuth client.'

export const enabledTitle = (name: string) => `${name} enabled`

const listNames = (names: string[]) =>
  names.length <= 2 ? names.join(' and ') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`

export const enabledFor = (names: string[]) => `Enabled for ${listNames(names)}.`

export const OAUTH_PEOPLE_CONNECT =
  'People connect from My connections with their own account; its tools appear when the first person signs in.'

export function enabledLines(
  groupNames: string[],
  oauth: boolean,
  allowWrites: boolean,
  discovery: { attempted: boolean; error?: string | null; listed: number; registered: number },
): string[] {
  const first = enabledFor(groupNames)
  if (oauth) return [`${first} ${OAUTH_PEOPLE_CONNECT}`]
  const writes = allowWrites
    ? 'Write tools are allowed.'
    : 'Write tools are off. Turn them on from the source page.'
  if (discovery.error) {
    return [
      `${first} The tool list could not be read: ${withoutTrailingDot(discovery.error)}.`,
      'Open the source to try again.',
    ]
  }
  if (discovery.listed === 0) {
    return [
      `${first} It didn't report any tools yet, so there is nothing to use.`,
      'Open the source later if the server starts offering tools.',
    ]
  }
  return [`${first} ${pluralize(discovery.listed, 'tool')} found.`, writes]
}

export const TUNING_HINT = 'Tune individual tools from the source page.'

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

export const setupCancelled = (name: string) =>
  `${name} setup was cancelled and the incomplete source removed.`

export const removeFailed = (name: string, reason: string) =>
  `Couldn't remove the incomplete ${name} source: ${reason}. It's still in the list.`

export type NoticeKind = 'success' | 'warning' | 'error'

export function unfinishedNotice(phase: ConnectPhase): { text: string; kind: NoticeKind } | null {
  if (phase.kind === 'enable') {
    return {
      text:
        phase.entry.auth_type === 'oauth'
          ? `${phase.entry.name} was added for admins only. Open it from the list to enable it for others.`
          : `${phase.entry.name} was added but isn't enabled for anyone yet. Open it from the list to enable it.`,
      kind: 'warning',
    }
  }
  if (phase.kind === 'form' || phase.kind === 'oauth-manual') {
    return {
      text: `${phase.entry.name} was added but can't connect yet. Open it from the list to finish setting it up, or remove it.`,
      kind: 'warning',
    }
  }
  return null
}
