import { findMentionToken, type PromptCommand } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type RefObject } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import {
  artifactMentions,
  insertMention,
  mentionCommands,
  mentionFromCommand,
  personMentions,
  tableMentions,
  type MentionItem,
} from './mentions'

const QUERY = { staleTime: 60_000, retry: false, meta: { errorShownInline: true } } as const

export const useMentions = (
  api: ApiClient,
  people: boolean,
  value: string,
  onValueChange: (value: string) => void,
  textareaRef: RefObject<HTMLTextAreaElement | null>,
) => {
  const [wanted, setWanted] = useState(false)
  const typed =
    findMentionToken(value, textareaRef.current?.selectionStart ?? value.length)?.query ?? ''
  const [needle, setNeedle] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setNeedle(typed.trim()), 150)
    return () => clearTimeout(timer)
  }, [typed])
  const tables = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'tables'],
    queryFn: () => unwrap(api.GET('/api/catalog/tables')).then((r) => tableMentions(r.tables)),
    enabled: wanted,
  })
  const artifacts = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'artifacts', needle],
    queryFn: () =>
      unwrap(
        api.GET('/api/artifacts', { params: { query: { limit: 50, q: needle || undefined } } }),
      ).then((r) => artifactMentions(r.data)),
    enabled: wanted,
    placeholderData: keepPreviousData,
  })
  const users = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'people', needle],
    queryFn: () =>
      unwrap(
        api.GET('/api/users', { params: { query: { limit: 100, search: needle || undefined } } }),
      ).then(personMentions),
    enabled: wanted && people,
    placeholderData: keepPreviousData,
  })
  const items = useMemo<MentionItem[]>(
    () => [...(tables.data ?? []), ...(artifacts.data ?? []), ...(users.data ?? [])],
    [tables.data, artifacts.data, users.data],
  )
  const commands = useMemo<PromptCommand[]>(() => mentionCommands(items, typed), [items, typed])
  const onSelect = useCallback(
    (command: PromptCommand) => {
      const item = mentionFromCommand(command, items)
      if (!item) return
      requestAnimationFrame(() => {
        const el = textareaRef.current
        const caret = el?.selectionStart ?? value.length
        const next = insertMention(el?.value ?? value, caret, item)
        onValueChange(next.value)
        requestAnimationFrame(() => textareaRef.current?.setSelectionRange(next.caret, next.caret))
      })
    },
    [items, onValueChange, textareaRef, value],
  )
  return { commands, onSelect, want: () => setWanted(true), loading: wanted && tables.isPending }
}
