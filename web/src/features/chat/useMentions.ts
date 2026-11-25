import { findMentionToken, type PromptCommand } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState, type RefObject } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { chatApi } from './api'
import {
  agentMentions,
  artifactMentions,
  mentionCommands,
  personMentions,
  tableMentions,
  type MentionItem,
} from './mentions'

const QUERY = { staleTime: 60_000, retry: false, meta: { errorShownInline: true } } as const

export const useMentions = (
  api: ApiClient,
  people: boolean,
  agents: boolean,
  value: string,
  textareaRef: RefObject<HTMLTextAreaElement | null>,
  self: string | null = null,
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
        api.GET('/api/artifacts', {
          params: { query: { include_trashed: false, limit: 50, q: needle || undefined } },
        }),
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
  const handTo = useQuery({
    ...QUERY,
    queryKey: ['chat', 'mentions', 'agents', self],
    queryFn: () =>
      chatApi(api)
        .agents()
        .then((rows) => agentMentions(rows, self)),
    enabled: wanted && agents,
  })
  const items = useMemo<MentionItem[]>(
    () => [
      ...(agents ? (handTo.data ?? []) : []),
      ...(tables.data ?? []),
      ...(artifacts.data ?? []),
      ...(users.data ?? []),
    ],
    [agents, handTo.data, tables.data, artifacts.data, users.data],
  )
  const commands = useMemo<PromptCommand[]>(() => mentionCommands(items, typed), [items, typed])
  return { commands, want: () => setWanted(true), loading: wanted && tables.isPending }
}
