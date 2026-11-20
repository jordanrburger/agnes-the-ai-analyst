import { SearchInput } from '@keboola/design'
import { useEffect, useRef, useState, type Ref } from 'react'

const SEARCH_DELAY_MS = 300

export interface DebouncedSearchInputProps {
  q: string | undefined
  label: string
  placeholder: string
  inputRef?: Ref<HTMLInputElement>
  maxLength?: number
  onCommit: (next: string) => void
}

export function DebouncedSearchInput({
  q,
  label,
  placeholder,
  inputRef,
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
      role="searchbox"
      aria-label={label}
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
