import type { CatalogEntry, OAuthDiscoveryDetail } from './types'

export type ConnectPhase =
  | { kind: 'browse' }
  | { kind: 'form'; entry: CatalogEntry; failure: string | null }
  | { kind: 'enable'; entry: CatalogEntry; signInRedirectUri: string | null }
  | { kind: 'oauth-manual'; entry: CatalogEntry; detail: OAuthDiscoveryDetail }
  | {
      kind: 'result'
      entry: CatalogEntry
      sourceId: string
      title: string
      lines: string[]
      signInRedirectUri: string | null
      oauth: boolean
    }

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
  selectedGroups: ReadonlySet<string>
  groupsChosen: boolean
  allowWrites: boolean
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
  | { type: 'enable'; entry: CatalogEntry; signInRedirectUri: string | null }
  | {
      type: 'result'
      entry: CatalogEntry
      sourceId: string
      title: string
      lines: string[]
      signInRedirectUri: string | null
      oauth: boolean
    }
  | { type: 'leaving'; leaving: boolean }
  | { type: 'default-groups'; ids: ReadonlySet<string> }
  | { type: 'select-groups'; ids: ReadonlySet<string> }
  | { type: 'allow-writes'; on: boolean }

export const initialConnectState: ConnectState = {
  phase: { kind: 'browse' },
  error: null,
  errorLink: null,
  busy: false,
  progress: null,
  leaving: false,
  selectedGroups: new Set(),
  groupsChosen: false,
  allowWrites: false,
  sourceId: null,
  nameOverride: null,
}

const cleared = { error: null, errorLink: null }

export function connectReducer(state: ConnectState, action: ConnectAction): ConnectState {
  switch (action.type) {
    case 'reset':
      return { ...initialConnectState, selectedGroups: new Set() }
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
    case 'enable':
      return {
        ...state,
        phase: {
          kind: 'enable',
          entry: action.entry,
          signInRedirectUri: action.signInRedirectUri,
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
          signInRedirectUri: action.signInRedirectUri,
          oauth: action.oauth,
        },
      }
    case 'leaving':
      return { ...state, leaving: action.leaving }
    case 'default-groups':
      if (state.groupsChosen) return state
      if (
        state.selectedGroups.size === action.ids.size &&
        [...action.ids].every((id) => state.selectedGroups.has(id))
      )
        return state
      return { ...state, selectedGroups: action.ids }
    case 'select-groups':
      return { ...state, selectedGroups: action.ids, groupsChosen: true }
    case 'allow-writes':
      return { ...state, allowWrites: action.on }
  }
}

export const hasSource = (state: ConnectState) => state.sourceId !== null

export const isAbandonable = (state: ConnectState) =>
  hasSource(state) && (state.phase.kind === 'oauth-manual' || state.phase.kind === 'form')
