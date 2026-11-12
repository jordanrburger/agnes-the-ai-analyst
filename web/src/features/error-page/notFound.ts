import type { PageError } from '../../bootstrap'

export const NOT_FOUND: PageError = {
  code: 404,
  title: 'This page doesn’t exist',
  explain: 'The link may be old, or whatever it pointed to was renamed or deleted.',
  tone: 'gone',
  reason: null,
  request_id: null,
  debug: null,
}
