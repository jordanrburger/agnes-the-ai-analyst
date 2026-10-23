import type { PromptCommand } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useState, type RefObject } from 'react'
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
  const tables = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'tables'],
    queryFn: () => unwrap(api.GET('/api/catalog/tables')).then((r) => tableMentions(r.tables)),
    enabled: wanted,
  })
  const artifacts = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'artifacts'],
    queryFn: () =>
      unwrap(api.GET('/api/artifacts', { params: { query: { limit: 50 } } })).then((r) =>
        artifactMentions(r.data),
      ),
    enabled: wanted,
  })
  const users = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'people'],
    queryFn: () =>
      unwrap(api.GET('/api/users', { params: { query: { limit: 100 } } })).then(personMentions),
    enabled: wanted && people,
  })
  const items = useMemo<MentionItem[]>(
    () => [...(tables.data ?? []), ...(artifacts.data ?? []), ...(users.data ?? [])],
    [tables.data, artifacts.data, users.data],
  )
  const commands = useMemo<PromptCommand[]>(() => mentionCommands(items), [items])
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
