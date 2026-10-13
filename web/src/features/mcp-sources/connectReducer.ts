import type { CatalogEntry, DiscoveredTool, OAuthDiscoveryDetail } from './types'

export type Reached = { toolsRegistered: boolean; accessGranted: boolean }

export type ConnectPhase =
  | { kind: 'browse' }
  | { kind: 'form'; entry: CatalogEntry; failure: string | null }
  | { kind: 'curation'; entry: CatalogEntry; tools: DiscoveredTool[] }
  | { kind: 'grant'; entry: CatalogEntry; registered: number; skipped: string[] }
  | { kind: 'oauth-done'; entry: CatalogEntry; signInRedirectUri: string | null }
  | { kind: 'oauth-manual'; entry: CatalogEntry; detail: OAuthDiscoveryDetail }
  | ({
      kind: 'result'
      entry: CatalogEntry
      sourceId: string
      title: string
      lines: string[]
    } & Reached)

export interface ErrorLink {
  label: string
  href: string
}

export interface ConnectState {
  phase: ConnectPhase
  error: string | null
  errorLink: ErrorLink | null
  busy: boolean
  progress: string | null
  leaving: boolean
  selectedTools: ReadonlySet<string>
  selectedGroups: ReadonlySet<string>
  sourceId: string | null
  nameOverride: string | null
}

export type ConnectAction =
  | { type: 'reset' }
  | { type: 'choose'; entry: CatalogEntry }
  | { type: 'back' }
  | { type: 'start'; cancelLeaving: boolean }
  | { type: 'idle' }
  | { type: 'progress'; text: string }
  | { type: 'fail'; message: string; link?: ErrorLink | null }
  | { type: 'hold'; sourceId: string }
  | { type: 'name-taken'; alternative: string; message: string }
  | { type: 'form-failed'; entry: CatalogEntry; failure: string; link?: ErrorLink | null }
  | { type: 'oauth-manual'; entry: CatalogEntry; detail: OAuthDiscoveryDetail }
  | { type: 'oauth-done'; entry: CatalogEntry; signInRedirectUri: string | null }
  | { type: 'curation'; entry: CatalogEntry; tools: DiscoveredTool[] }
  | { type: 'grant'; entry: CatalogEntry; registered: number; skipped: string[] }
  | ({
      type: 'result'
      entry: CatalogEntry
      sourceId: string
      title: string
      lines: string[]
    } & Reached)
  | { type: 'leaving'; leaving: boolean }
  | { type: 'select-tools'; names: ReadonlySet<string> }
  | { type: 'select-groups'; ids: ReadonlySet<string> }

export const initialConnectState: ConnectState = {
  phase: { kind: 'browse' },
  error: null,
  errorLink: null,
  busy: false,
  progress: null,
  leaving: false,
  selectedTools: new Set(),
  selectedGroups: new Set(),
  sourceId: null,
  nameOverride: null,
}

const cleared = { error: null, errorLink: null }

export function connectReducer(state: ConnectState, action: ConnectAction): ConnectState {
  switch (action.type) {
    case 'reset':
      return { ...initialConnectState, selectedTools: new Set(), selectedGroups: new Set() }
    case 'choose':
      return {
        ...state,
        ...cleared,
        sourceId: null,
        nameOverride: null,
        phase: { kind: 'form', entry: action.entry, failure: null },
      }
    case 'back':
      return { ...state, ...cleared, phase: { kind: 'browse' } }
    case 'start':
      return {
        ...state,
        ...cleared,
        busy: true,
        leaving: action.cancelLeaving ? false : state.leaving,
      }
    case 'idle':
      return { ...state, busy: false, progress: null }
    case 'progress':
      return { ...state, progress: action.text }
    case 'fail':
      return { ...state, error: action.message, errorLink: action.link ?? null }
    case 'hold':
      return { ...state, sourceId: action.sourceId }
    case 'name-taken':
      return {
        ...state,
        nameOverride: action.alternative,
        error: action.message,
        errorLink: null,
      }
    case 'form-failed':
      return {
        ...state,
        phase: { kind: 'form', entry: action.entry, failure: action.failure },
        error: action.failure,
        errorLink: action.link ?? null,
      }
    case 'oauth-manual':
      return {
        ...state,
        phase: { kind: 'oauth-manual', entry: action.entry, detail: action.detail },
      }
    case 'oauth-done':
      return {
        ...state,
        phase: {
          kind: 'oauth-done',
          entry: action.entry,
          signInRedirectUri: action.signInRedirectUri,
        },
      }
    case 'curation':
      return {
        ...state,
        selectedTools: new Set(action.tools.filter((t) => t.readOnly).map((t) => t.name)),
        phase: { kind: 'curation', entry: action.entry, tools: action.tools },
      }
    case 'grant':
      return {
        ...state,
        phase: {
          kind: 'grant',
          entry: action.entry,
          registered: action.registered,
          skipped: action.skipped,
        },
      }
    case 'result':
      return {
        ...state,
        ...cleared,
        phase: {
          kind: 'result',
          entry: action.entry,
          sourceId: action.sourceId,
          title: action.title,
          lines: action.lines,
          toolsRegistered: action.toolsRegistered,
          accessGranted: action.accessGranted,
        },
      }
    case 'leaving':
      return { ...state, leaving: action.leaving }
    case 'select-tools':
      return { ...state, selectedTools: action.names }
    case 'select-groups':
      return { ...state, selectedGroups: action.ids }
  }
}

export const hasSource = (state: ConnectState) => state.sourceId !== null

export const isAbandonable = (state: ConnectState) =>
  hasSource(state) && (state.phase.kind === 'oauth-manual' || state.phase.kind === 'form')
