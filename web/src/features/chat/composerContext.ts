import type { ChatAbout } from '../../patterns/askHandoff'
import type { SelectionWire } from './contextSelection'

export interface RunReference {
  runId: string
  headline: string
}

export interface HomeAbout {
  about: ChatAbout
  text: string
}

export interface ReplyTarget {
  turnId: string
  text: string
  author: string
  own?: boolean
}

export interface ComposerContext {
  selection: SelectionWire | null
  run: RunReference | null
  about: HomeAbout | null
  reply?: ReplyTarget | null
}

export const EMPTY_CONTEXT: ComposerContext = {
  selection: null,
  run: null,
  about: null,
  reply: null,
}

export const isEmptyContext = (context: ComposerContext) =>
  context.selection === null && context.run === null && context.about === null && !context.reply

export const aboutFor = (
  context: Pick<ComposerContext, 'run' | 'about'>,
  text: string,
): HomeAbout | null =>
  context.run === null &&
  context.about !== null &&
  (context.about.about.kind === 'documents' || text.trim().startsWith(context.about.text))
    ? context.about
    : null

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
  about: current.about === taken.about ? null : current.about,
  reply: current.reply === taken.reply ? null : (current.reply ?? null),
})

export const restoreContext = (
  current: ComposerContext,
  taken: ComposerContext,
): ComposerContext => ({
  selection: current.selection ?? taken.selection,
  run: current.run ?? taken.run,
  about: current.about ?? taken.about,
  reply: current.reply ?? taken.reply ?? null,
})
