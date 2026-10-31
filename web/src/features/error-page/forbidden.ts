import type { PageError } from '../../bootstrap'

export const FORBIDDEN: PageError = {
  code: 403,
  title: 'You don’t have access to this',
  explain:
    'It’s limited to a group you’re not in. Your workspace admins can add you — it takes one grant.',
  tone: 'locked',
  reason: null,
  request_id: null,
  debug: null,
}
