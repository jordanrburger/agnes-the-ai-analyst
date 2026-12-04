import { apiErrorCode, humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { SHARING_LABEL } from '../../patterns'
import { LEVELS } from '../share-dialog/model'
import type { ArtifactDetail } from './api'
import { pluralize } from '../../patterns/pluralize'

export type Reach = 'public' | 'everyone' | 'private'

export const reachOf = (artifact: ArtifactDetail, publicLinks = true): Reach =>
  artifact.visibility === 'public' && publicLinks
    ? 'public'
    : artifact.instance_audience === 'everyone'
      ? 'everyone'
      : 'private'

export const isReach = (value: string): value is Reach =>
  value === 'public' || value === 'everyone' || value === 'private'

export function reachChoices(brand: string, publicLinks: boolean) {
  return [
    {
      value: 'private' as const,
      title: 'Only people with access',
      description: 'Only you and the people and groups above can open it.',
    },
    {
      value: 'everyone' as const,
      title: SHARING_LABEL.everyone,
      description: `Anyone signed in to ${brand} can open it.`,
    },
    ...(publicLinks
      ? [
          {
            value: 'public' as const,
            title: SHARING_LABEL.public,
            description: 'Anyone with the link can open it, signed in or not.',
          },
        ]
      : []),
  ]
}

export const ROLE_ITEMS = LEVELS.map(([value, label]) => ({ value, label }))

export const roleLabel = (level: string | null | undefined) =>
  LEVELS.find(([value]) => value === (level || 'read'))?.[1] ?? 'Reader'

export const ROLE_LEGEND =
  'Reader reads. Commenter reads and comments. Editor publishes new versions and changes settings.'

export function groupAudience(group: {
  is_everyone?: boolean | null
  members?: number | null
}): string | null {
  if (group.is_everyone) return SHARING_LABEL.everyone
  if (group.members == null) return null
  return pluralize(group.members, 'member')
}

export function addPersonProblem(
  people: readonly { email: string }[],
  email: string,
): string | null {
  return people.some((p) => p.email.toLowerCase() === email.toLowerCase())
    ? `${email} already has access to this artifact.`
    : null
}

export interface RuleState {
  comments_open: boolean
  comments_visible: boolean
  form_responses: boolean
  live_cursors?: boolean
}

export const rulesOf = (artifact: ArtifactDetail): RuleState => ({
  comments_open: Boolean(artifact.comments_open),
  comments_visible: Boolean(artifact.comments_visible),
  form_responses: Boolean(artifact.form_responses),
  ...(typeof artifact.live_cursors === 'boolean' ? { live_cursors: artifact.live_cursors } : {}),
})

export const RULES: readonly {
  key: keyof RuleState
  label: string
  hint: string
  on: string
  off: string
  standard: boolean
  changed: string
}[] = [
  {
    key: 'comments_open',
    label: 'Anyone who can open it may comment',
    hint: 'Off: only Commenters and Editors may comment.',
    on: 'Anyone who can open it may comment.',
    off: 'Only Commenters and Editors may comment.',
    standard: true,
    changed: 'Only Commenters and Editors comment',
  },
  {
    key: 'comments_visible',
    label: 'Comments are visible to everyone who can open it',
    hint: 'Off: each person sees only their own comments; Editors see all.',
    on: 'Comments are visible to everyone who can open it.',
    off: 'Each person sees only their own comments; Editors see all.',
    standard: true,
    changed: 'Comments private',
  },
  {
    key: 'form_responses',
    label: 'The document may ask readers to send answers',
    hint: 'On: the document can offer a send button; the reader confirms every answer, which is stored as a comment.',
    on: 'The document may ask readers to send answers.',
    off: 'The document cannot ask readers to send answers.',
    standard: false,
    changed: 'Asks for answers',
  },
  {
    key: 'live_cursors',
    label: 'Live cursors',
    hint: 'Readers see each other’s cursors. Needs the reader menu on.',
    on: 'Readers see each other’s cursors.',
    off: 'Readers do not see each other’s cursors.',
    standard: true,
    changed: 'No live cursors',
  },
]

export const changedRules = (rules: RuleState): string[] =>
  RULES.filter((rule) => rules[rule.key] !== undefined && rules[rule.key] !== rule.standard).map(
    (rule) => rule.changed,
  )

export const rulesSummary = (rules: RuleState): string =>
  changedRules(rules).join(' · ') || 'Default rules'

export const MIN_LINK_PASSWORD_LENGTH = 8

export function passwordProblem(
  reach: Reach,
  requirePassword: boolean,
  typed: string,
  stored: boolean,
): string | null {
  if (reach !== 'public' || !requirePassword) return null
  const password = typed.trim()
  if (!password) return stored ? null : 'Enter a password, or untick Require a password.'
  return Array.from(password).length < MIN_LINK_PASSWORD_LENGTH
    ? `The password needs at least ${MIN_LINK_PASSWORD_LENGTH} characters.`
    : null
}

export function serverMessage(error: Error): string {
  if (!(error instanceof ApiError)) return error.message
  if (apiErrorCode(error) === 'audience_exceeded') return humanError(error)
  const [firstFieldError] = error.fieldErrors
  if (firstFieldError) return firstFieldError.message
  if (error.detail && typeof error.detail === 'object') {
    const { message, error: code } = error.detail as { message?: unknown; error?: unknown }
    if (typeof message === 'string' && message) return message
    if (typeof code === 'string' && code) return code
  }
  return error.message
}
