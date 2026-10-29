import { humanize, isObj } from './present'

const ACTION_LABELS: Record<string, string> = {
  'artifact.update': 'Update an artifact',
  'slack.post_message': 'Post to Slack',
  'email.send': 'Send an email',
  'jira.create_issue': 'Create a Jira issue',
  'linear.create_comment': 'Comment in Linear',
  'phone.call': 'Phone call',
  'agent.start': 'Start an agent',
}

export const LONG_TEXT = 80
export const PREVIEW_CHARS = 4000

export function actionLabel(contract: string | null | undefined): string {
  if (!contract) return 'An action'
  return ACTION_LABELS[contract] ?? contract
}

export function approvalTitle(
  step: string | null | undefined,
  contract: string | null | undefined,
): string {
  const action = actionLabel(contract)
  return step ? `${humanize(step)} · ${action}` : action
}

function isHidden(code: number): boolean {
  return (
    (code <= 0x1f && code !== 0x09 && code !== 0x0a && code !== 0x0d) ||
    code === 0x7f ||
    code === 0xad ||
    code === 0x180e ||
    (code >= 0x200b && code <= 0x200f) ||
    (code >= 0x202a && code <= 0x202e) ||
    (code >= 0x2060 && code <= 0x2064) ||
    (code >= 0x2066 && code <= 0x2069) ||
    code === 0xfeff
  )
}

export function hasHiddenChars(text: string): boolean {
  for (let i = 0; i < text.length; i += 1) {
    if (isHidden(text.charCodeAt(i))) return true
  }
  return false
}

export function escapeHidden(text: string): string {
  let out = ''
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i)
    out += isHidden(code) ? `\\u${code.toString(16).toUpperCase().padStart(4, '0')}` : text[i]
  }
  return out
}

export function isPlainLine(text: string): boolean {
  return (
    text.length <= LONG_TEXT && !/[\n\r\t]/.test(text) && text === text.trim() && !/ {2}/.test(text)
  )
}

export function previewOf(text: string): string {
  if (text.length <= PREVIEW_CHARS) return text
  const cut = text.charCodeAt(PREVIEW_CHARS - 1)
  return text.slice(0, cut >= 0xd800 && cut <= 0xdbff ? PREVIEW_CHARS - 1 : PREVIEW_CHARS)
}

export function envelopeInput(payload: unknown): [string, unknown][] | null {
  if (!isObj(payload) || typeof payload.contract !== 'string' || !isObj(payload.input)) return null
  return Object.entries(payload.input)
}

export function prettyJson(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? 'null'
}
