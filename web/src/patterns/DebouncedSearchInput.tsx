import { SearchInput } from '@keboola/design'
import { useEffect, useRef, useState, type KeyboardEvent, type Ref } from 'react'

const SEARCH_DELAY_MS = 300

export interface SearchSuggestions {
  listId: string
  open: boolean
  activeId?: string
  onKeyDown: (event: KeyboardEvent<HTMLInputElement>) => void
}

export interface DebouncedSearchInputProps {
  q: string | undefined
  label: string
  placeholder: string
  inputRef?: Ref<HTMLInputElement>
  suggestions?: SearchSuggestions
  maxLength?: number
  onCommit: (next: string) => void
}

export function DebouncedSearchInput({
  q,
  label,
  placeholder,
  inputRef,
  suggestions,
  maxLength,
  onCommit,
}: DebouncedSearchInputProps) {
  const [draft, setDraft] = useState(q ?? '')
  const latestQ = useRef(q)
  latestQ.current = q
  const latestCommit = useRef(onCommit)
  latestCommit.current = onCommit
  useEffect(() => {
    const current = q ?? ''
    setDraft((d) => (d.trim() === current ? d : current))
  }, [q])
  useEffect(() => {
    const next = draft.trim()
    if (next === (latestQ.current ?? '')) return
    const timer = window.setTimeout(() => {
      if (next !== (latestQ.current ?? '')) latestCommit.current(next)
    }, SEARCH_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [draft])
  return (
    <SearchInput
      ref={inputRef}
      className="fbar__search-input"
      role={suggestions ? 'combobox' : 'searchbox'}
      aria-label={label}
      aria-autocomplete={suggestions ? 'list' : undefined}
      aria-expanded={suggestions?.open}
      aria-controls={suggestions?.open ? suggestions.listId : undefined}
      aria-activedescendant={suggestions?.open ? suggestions.activeId : undefined}
      onKeyDown={suggestions?.onKeyDown}
      placeholder={placeholder}
      aria-keyshortcuts={inputRef ? '/' : undefined}
      autoComplete="off"
      value={draft}
      maxLength={maxLength}
      disableDebounce
      allowClear
      onValueChange={setDraft}
    />
  )
}
