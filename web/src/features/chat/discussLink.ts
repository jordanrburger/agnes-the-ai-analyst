export interface DiscussSearch {
  artifact?: string
  data_app?: string
  ask?: string
  v?: string
  comment?: string
  action_preview?: string
  action?: string
  session?: string
  agent?: string
  q?: string
}

export type DiscussIntent =
  | { kind: 'none' }
  | { kind: 'conflict' }
  | {
      kind: 'artifact'
      artifact: string
      ask: boolean
      version: number | null
      comment: string | null
    }
  | { kind: 'data_app'; slug: string }
  | { kind: 'action'; artifact: string; action: string; preview: string }

const VERSION_MAX = 2_147_483_647
const ACTION_CONFLICTS: readonly (keyof DiscussSearch)[] = [
  'session',
  'comment',
  'ask',
  'q',
  'agent',
]

export const parseVersion = (raw: string | undefined): number | null => {
  if (raw === undefined || !/^[1-9][0-9]{0,9}$/.test(raw)) return null
  const n = Number(raw)
  return n <= VERSION_MAX ? n : null
}

export const intentKey = (intent: DiscussIntent): string | null => {
  if (intent.kind === 'none') return null
  if (intent.kind === 'conflict') return 'conflict'
  if (intent.kind === 'artifact') {
    return JSON.stringify(['artifact', intent.artifact, intent.ask, intent.version, intent.comment])
  }
  if (intent.kind === 'data_app') return JSON.stringify(['data_app', intent.slug])
  return JSON.stringify(['action', intent.artifact, intent.action, intent.preview])
}

export const intentOf = (search: DiscussSearch): DiscussIntent => {
  if (search.action_preview) {
    const conflict =
      !search.artifact ||
      !search.action ||
      ACTION_CONFLICTS.some((key) => search[key] !== undefined)
    if (conflict) return { kind: 'conflict' }
    return {
      kind: 'action',
      artifact: search.artifact ?? '',
      action: search.action ?? '',
      preview: search.action_preview,
    }
  }
  if (search.artifact && !search.session) {
    return {
      kind: 'artifact',
      artifact: search.artifact,
      ask: search.ask === '1',
      version: parseVersion(search.v),
      comment: search.comment ?? null,
    }
  }
  if (search.data_app && !search.session && !search.artifact) {
    return { kind: 'data_app', slug: search.data_app }
  }
  return { kind: 'none' }
}

export const linkParams: readonly (keyof DiscussSearch)[] = [
  'artifact',
  'data_app',
  'ask',
  'v',
  'comment',
  'action_preview',
  'action',
  'q',
]
