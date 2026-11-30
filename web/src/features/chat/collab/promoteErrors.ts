import type { PlacedErrors } from '../../../api/errorMessages'
import { channelErrorCode } from '../../channels/errors'
import { collabErrorText } from './collabCopy'

export const PROMOTE_FIELDS = {
  title: [],
  goal: [],
  invitees: [
    'invitee_not_found',
    'invitee_lacks_chat',
    'invitee_is_you',
    'too_many_invitees',
    'already_member',
    'already_invited',
  ],
  message: [],
  guard_rails: ['guard_rails_required', 'guard_rails_too_long', 'guard_rails_contains_secret'],
} as const satisfies Record<string, readonly string[]>

export type PromoteField = keyof typeof PROMOTE_FIELDS

export const PROMOTE_FIELD_IDS: readonly { field: PromoteField; id: string }[] = [
  { field: 'title', id: 'collab-promote-title' },
  { field: 'goal', id: 'collab-promote-goal' },
  { field: 'invitees', id: 'collab-promote-people' },
  { field: 'message', id: 'collab-promote-message' },
  { field: 'guard_rails', id: 'collab-promote-rails' },
]

export const promoteFieldText = (
  error: unknown,
  placed: PlacedErrors,
  field: PromoteField,
): string | undefined => {
  const text = placed.at(field)
  const code = channelErrorCode(error)
  const ownCode = code !== undefined && (PROMOTE_FIELDS[field] as readonly string[]).includes(code)
  return text && ownCode ? collabErrorText(error, text) : text
}
