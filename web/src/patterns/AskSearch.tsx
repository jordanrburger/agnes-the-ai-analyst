import { Sparkles } from '@keboola/design/icons'
import type { KeyboardEvent, ReactNode } from 'react'
import { useBrand } from '../brand'
import { looksLikeAsk, parseAsk, understood, type AskIntent, type AskVocabulary } from './askQuery'
import './AskSearch.css'

export interface IndexAsk {
  vocabulary: AskVocabulary
  apply: (intent: AskIntent) => void
}

const SCOPE_LABEL: Record<string, string> = {
  mine: 'Made by you',
  shared: 'Sent to you',
  watching: 'Watching',
  archived: 'Archived',
  pinned: 'Pinned',
}

const sinceLabel = (days: number) =>
  days <= 1
    ? 'Today'
    : days <= 2
      ? 'Since yesterday'
      : days <= 7
        ? 'Last 7 days'
        : days <= 14
          ? 'Last 14 days'
          : days <= 30
            ? 'Last 30 days'
            : days <= 90
              ? 'Last 90 days'
              : 'Last year'

export function askChips(intent: AskIntent, vocabulary: AskVocabulary) {
  const kindLabel = (value: string) => {
    const word = Object.entries(vocabulary.kinds ?? {}).find(([, v]) => v === value)?.[0] ?? value
    return word.charAt(0).toUpperCase() + word.slice(1)
  }
  const personName = (id: string) => vocabulary.people?.find((p) => p.id === id)?.name ?? id
  const labels = vocabulary.labels ?? {}
  return [
    ...intent.kinds.map((kind) => ({
      key: `kind:${kind}`,
      label: labels.kind ?? 'Kind',
      value: kindLabel(kind),
    })),
    ...(intent.scope ? [{ key: 'scope', label: '', value: SCOPE_LABEL[intent.scope] ?? '' }] : []),
    ...intent.people.map((id) => ({
      key: `person:${id}`,
      label: labels.person ?? 'Owner',
      value: personName(id),
    })),
    ...(intent.sinceDays
      ? [{ key: 'since', label: labels.since ?? 'Edited', value: sinceLabel(intent.sinceDays) }]
      : []),
    ...(intent.text ? [{ key: 'text', label: labels.text ?? 'Search', value: intent.text }] : []),
  ]
}

export function useAskSearch(
  value: string | undefined,
  ask: IndexAsk | undefined,
  onText: ((text: string) => void) | undefined,
) {
  const intent = ask && value ? parseAsk(value, ask.vocabulary) : null
  const ready = Boolean(intent && value && looksLikeAsk(value) && understood(intent))
  const run = () => {
    if (!ask || !intent || !ready) return
    ask.apply(intent)
    onText?.(intent.text)
  }
  const onKeyDownCapture = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key !== 'Enter' || !ready || event.nativeEvent.isComposing) return
    const typed = (event.target as HTMLInputElement).value
    if (typeof typed === 'string' && typed.trim() !== (value ?? '').trim()) return
    event.preventDefault()
    event.stopPropagation()
    run()
  }
  return { intent, ready, run, onKeyDownCapture }
}

export function AskSearchField({
  ready,
  children,
  onKeyDownCapture,
}: {
  ready: boolean
  children: ReactNode
  onKeyDownCapture: (event: KeyboardEvent<HTMLElement>) => void
}) {
  return (
    <div
      className="ask-search"
      data-ready={ready ? '' : undefined}
      onKeyDownCapture={onKeyDownCapture}
    >
      {children}
    </div>
  )
}

export function AskSearchHint({
  intent,
  vocabulary,
  onApply,
}: {
  intent: AskIntent
  vocabulary: AskVocabulary
  onApply: () => void
}) {
  const brand = useBrand()
  const chips = askChips(intent, vocabulary)
  return (
    <div className="ask-search__hint">
      <Sparkles aria-hidden size={14} className="ask-search__spark" />
      <span className="ask-search__lead">{brand.full} understood</span>
      {chips.map((chip) => (
        <span key={chip.key} className="ask-search__chip">
          {chip.label && <span className="ask-search__chip-label">{chip.label}</span>}
          {chip.value}
        </span>
      ))}
      <button type="button" className="ask-search__apply" onClick={onApply}>
        Apply <kbd>↵</kbd>
      </button>
    </div>
  )
}
