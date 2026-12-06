import { useCallback, useState, type ReactNode } from 'react'
import { Note } from '../../../patterns'
import type { Obj } from '../present'
import type { FieldChange } from './fields'

const REMOVED: Record<string, string> = {
  output_schema: 'answer fields',
  checks: 'checks',
  escalate: 'escalation',
}

function listed(words: readonly string[]): string {
  if (words.length < 2) return words.join('')
  return `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`
}

function removedWith(change: FieldChange): string[] {
  if (change.key !== 'answer') return []
  return (change.also ?? []).flatMap((next) => {
    const word = next.value === null ? REMOVED[next.key] : undefined
    return word ? [word] : []
  })
}

export function useRemovedWithAnswer(
  body: Obj | null | undefined,
  onChange: (change: FieldChange) => void,
): { onChange: (change: FieldChange) => void; note: ReactNode } {
  const [removed, setRemoved] = useState<readonly string[]>([])
  const watch = useCallback(
    (change: FieldChange) => {
      if (change.key === 'answer') setRemoved(removedWith(change))
      onChange(change)
    },
    [onChange],
  )
  if (removed.length === 0 || body?.answer !== 'none') return { onChange: watch, note: null }
  const what = listed(removed)
  return {
    onChange: watch,
    note: (
      <Note
        tone="neutral"
        heading={`${what.charAt(0).toUpperCase()}${what.slice(1)} removed`}
        onDismiss={() => setRemoved([])}
      >
        A step that only sends a message has none. Undo brings back what was removed.
      </Note>
    ),
  }
}
