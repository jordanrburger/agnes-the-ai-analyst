import { humanize, isObj, type StepTitles } from './present'

const ACTION_LABELS: Record<string, string> = {
  'artifact.update': 'Update an artifact',
  'slack.post_message': 'Post to Slack',
  'email.send': 'Send an email',
  'jira.create_issue': 'Create a Jira issue',
  'linear.create_comment': 'Comment in Linear',
  'phone.call': 'Phone call',
  'agent.start': 'Start an agent',
  'tool.write': 'Use a connected tool',
  'agnes.recipients': 'Approve the people to contact',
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
  titles?: StepTitles,
): string {
  const action = actionLabel(contract)
  return step ? `${titles?.get(step) ?? humanize(step)} · ${action}` : action
}

const HIDDEN =
  /(?![\t\n\r])(?:[\p{Cf}\p{Cc}\u180E\u115F\u1160\u3164\uFFA0\u2800]|\u034F|\p{Variation_Selector})/u
const HIDDEN_ALL = new RegExp(HIDDEN.source, 'gu')

export function hasHiddenChars(text: string): boolean {
  return HIDDEN.test(text)
}

export function hasHiddenDeep(value: unknown): boolean {
  if (typeof value === 'string') return hasHiddenChars(value)
  if (Array.isArray(value)) return value.some(hasHiddenDeep)
  if (isObj(value)) {
    return Object.entries(value).some(([key, v]) => hasHiddenChars(key) || hasHiddenDeep(v))
  }
  return false
}

function codeOf(char: string): string {
  const code = char.codePointAt(0) ?? 0
  const hex = code.toString(16).toUpperCase()
  return code > 0xffff ? `\\u{${hex}}` : `\\u${hex.padStart(4, '0')}`
}

export function escapeHidden(text: string, backslashes = true): string {
  const marked = backslashes ? text.replace(/\\/g, '\\\\') : text
  return marked.replace(HIDDEN_ALL, codeOf)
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

export interface ArtifactLead {
  artifact: string
  title: string | null
  note: string | null
}

export function artifactLead(
  contract: string | null | undefined,
  content: Record<string, unknown> | null | undefined,
  titles: Record<string, string> | null | undefined,
): ArtifactLead | null {
  if (contract !== 'artifact.update' || !content || !isObj(content.destination)) return null
  const artifact = content.destination.artifact
  if (typeof artifact !== 'string' || !artifact) return null
  const input = isObj(content.payload) && isObj(content.payload.input) ? content.payload.input : {}
  const note = typeof input.note === 'string' ? input.note : ''
  const title = titles?.artifact?.trim() || null
  return {
    artifact,
    title: title && hasHiddenChars(title) ? escapeHidden(title) : title,
    note: note && isPlainLine(note) && !hasHiddenChars(note) ? note : null,
  }
}

export interface DestinationName {
  id: string
  title: string
}

export function destinationNames(
  content: Record<string, unknown> | null | undefined,
  titles: Record<string, string> | null | undefined,
): Record<string, DestinationName> {
  if (!content || !isObj(content.destination) || !titles) return {}
  const names: Record<string, DestinationName> = {}
  for (const [field, id] of Object.entries(content.destination)) {
    const title = titles[field]?.trim()
    if (typeof id !== 'string' || !id || !title) continue
    names[field] = { id, title: hasHiddenChars(title) ? escapeHidden(title) : title }
  }
  return names
}

export function prettyJson(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? 'null'
}

export function originPath(source: {
  kind: string
  step?: string | null
  path?: readonly string[] | null
}): string {
  const path = source.path ?? []
  if (path.length === 0 || (source.kind === 'step' && path.length === 1 && path[0] === 'output'))
    return ''
  const where = source.kind === 'step' ? `step ${source.step ?? ''}` : source.kind
  return `${where}: ${path.join(' › ')}`
}

export function unavailableSentence(name: string | null | undefined): string {
  const who = name?.trim() ? `The approving agent ${name.trim()}` : 'The approving agent'
  return `${who} could not answer because of an error.`
}

export const UNAVAILABLE_HEADING = 'The approving agent could not answer'

export const UNAVAILABLE_NEXT =
  'Nothing was sent. Try again, or hand the approval to a person: the next approval stage when it is a person’s, otherwise the workflow’s owner.'
