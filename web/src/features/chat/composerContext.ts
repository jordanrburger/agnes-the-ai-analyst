import type { SelectionWire } from './contextSelection'

export interface RunReference {
  runId: string
  headline: string
}

export interface ComposerContext {
  selection: SelectionWire | null
  run: RunReference | null
}

export const EMPTY_CONTEXT: ComposerContext = { selection: null, run: null }

export const isEmptyContext = (context: ComposerContext) =>
  context.selection === null && context.run === null

export const runReference = (item: {
  run_id: string
  headline?: string | null
  schedule_name?: string | null
}): RunReference => ({
  runId: item.run_id,
  headline: item.headline || item.schedule_name || 'this run',
})

export const discardContext = (
  current: ComposerContext,
  taken: ComposerContext,
): ComposerContext => ({
  selection: current.selection === taken.selection ? null : current.selection,
  run: current.run?.runId === taken.run?.runId ? null : current.run,
})

export const restoreContext = (
  current: ComposerContext,
  taken: ComposerContext,
): ComposerContext => ({
  selection: current.selection ?? taken.selection,
  run: current.run ?? taken.run,
})
