export interface DockTarget {
  ref: string
  version: number
  title: string
  url: string
}

export interface DockSource {
  url?: string | null
  version?: number | null
  share_id?: string | null
  ref?: string | null
  artifact_id?: string | null
  title?: string | null
}

const TITLE_MAX = 120
const SHARE_URL = /^https?:\/\/[^/]+\/p\/([A-Za-z0-9_-]{1,128})\/?$/

export const cleanTitle = (title: string | null | undefined): string => {
  const trimmed = typeof title === 'string' ? title.trim() : ''
  return trimmed.length > TITLE_MAX ? `${trimmed.slice(0, TITLE_MAX - 1)}…` : trimmed
}

export const subjectTitle = (title: string): string => cleanTitle(title) || 'Untitled artifact'

export const dataAppTitle = (title: string): string => cleanTitle(title) || 'Untitled app'

export const subjectHref = (url: unknown): string =>
  typeof url === 'string' && (/^https?:\/\//.test(url) || /^\/(?!\/)/.test(url)) ? url : ''

export const readerUrl = (url: unknown, origin: string): string => {
  if (typeof url !== 'string' || !origin || !/^https?:\/\//.test(url)) return ''
  try {
    return new URL(url).origin === origin ? url : ''
  } catch {
    return ''
  }
}

export const httpHref = (url: unknown): string =>
  typeof url === 'string' && /^https?:\/\//.test(url) ? url : ''

export const targetFrom = (
  item: DockSource | null | undefined,
  origin: string,
): DockTarget | null => {
  if (!item) return null
  const url = readerUrl(item.url, origin)
  const version = item.version
  if (!url || typeof version !== 'number' || !Number.isInteger(version) || version < 1) return null
  const share = item.share_id || SHARE_URL.exec(url)?.[1] || ''
  const ref = share || item.ref || item.artifact_id || ''
  if (!ref) return null
  return { ref, version, title: cleanTitle(item.title), url: url.replace(/\/+$/, '') }
}

export const sameTarget = (a: DockTarget | null, b: DockTarget | null): boolean =>
  a !== null && b !== null && a.ref === b.ref && a.version === b.version

export const isReaderHost = (url: string, origin: string): boolean => {
  if (!origin) return false
  try {
    return new URL(url).origin === origin
  } catch {
    return false
  }
}

export const dockTitle = (target: DockTarget | null): string =>
  target ? `${target.title || 'Untitled artifact'} · v${target.version}` : 'Artifact'

export const frameUrl = (target: DockTarget, code: string): string =>
  `${target.url}/v/${encodeURIComponent(String(target.version))}/embed?c=${encodeURIComponent(code)}&ask=1`

export const NO_READER_HOST =
  'This instance has no reader host for this artifact, so it cannot be shown here.'
export const OPENING = 'Opening the document…'
export const OPEN_FAILED = 'The document could not be opened. Try again, or reload the page.'
export const GATE_PASSWORD =
  'This artifact is password-protected. Open it once on the reader host to unlock it, then show it here again.'
export const GATE_SIGN_IN =
  'Open the artifact once on the reader host to sign in there, then show it here again.'
export const GATE_NO_ACCESS =
  'This artifact isn’t shared with you. Admin rights alone don’t open its content. Ask its owner to share it.'
export const CANNOT_SHOW = 'This artifact cannot be shown beside the chat.'
export const STARTER_PROMPT = 'Summarize this artifact and its key numbers.'

export const gateCopy = (reason: unknown): string =>
  reason === 'password'
    ? GATE_PASSWORD
    : reason === 'no_access'
      ? GATE_NO_ACCESS
      : GATE_SIGN_IN

export const unreachableCopy = (brand: string): string =>
  `Could not reach ${brand} to open the document. Try again.`

export const mintErrorCopy = (status: number, code: string): string => {
  if (code === 'artifact_chat_disabled')
    return 'Chat about artifacts is turned off on this instance, so the document cannot be shown here.'
  if (code === 'version_not_found') return 'That version of the artifact is no longer available.'
  if (code === 'artifacts_disabled') return 'Artifacts are not available on this instance.'
  if (code === 'embed_codes_interactive_only')
    return 'The document can be shown here only in your own signed-in browser session.'
  if (status === 404 || code === 'artifact_not_found')
    return 'You cannot open this artifact with your access.'
  if (status === 409) return 'The document cannot be shown here right now.'
  return `The document could not be opened (${code || `HTTP ${status}`}). Try again, or reload the page.`
}

const own = (table: Readonly<Record<string, string>>, key: string): string | undefined =>
  Object.prototype.hasOwnProperty.call(table, key) ? table[key] : undefined

const REFUSAL_CLAUSE: Readonly<Record<string, string>> = {
  artifact_not_found: 'you no longer have access to the artifact',
  artifact_chat_disabled: 'chat about this artifact was turned off',
  companion_pin_changed: 'the agent pinned to the artifact changed',
  companion_agent_gone: 'the agent pinned to the artifact was deleted',
  companion_persona_changed: "the instructions for the artifact's chat changed",
  companion_version_unavailable: 'the version it was about is no longer available',
  companion_sender_mismatch: 'only the person who started it can continue it',
}

export const refusalCopy = (reason: string, title: string | null | undefined): string => {
  const cleaned = cleanTitle(title)
  const about = cleaned ? `about “${cleaned}” ` : 'about this artifact '
  const clause = own(REFUSAL_CLAUSE, reason) ?? 'it can no longer continue'
  return `This conversation ${about}was closed because ${clause}. Start a new conversation to go on.`
}

const SELECTION_REFUSAL: Readonly<Record<string, string>> = {
  artifact_not_found:
    'You cannot use a selection from that artifact with your access, so it was not sent.',
  artifact_chat_disabled: 'Chat about artifacts is turned off, so the selection was not sent.',
  selection_version_unavailable:
    'That version of the artifact is no longer available, so the selection was not sent.',
  selection_sender_not_owner:
    'Only the person who started this conversation can send a selection in it.',
}

export const isSelectionRefusal = (reason: string): boolean =>
  reason.startsWith('selection_') || own(SELECTION_REFUSAL, reason) !== undefined

export const selectionRefusalCopy = (reason: string): string =>
  own(SELECTION_REFUSAL, reason) ?? 'The selection could not be sent.'
