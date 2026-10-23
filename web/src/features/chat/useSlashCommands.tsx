import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { PromptCommand } from '@keboola/design'
import type { ChatApi } from './api'
import { SlashCommandRow } from './SlashCommandRow'
import { slashEmptyText, slashItems } from './slashCommands'

const EMPTY = { skills: [], commands: [] }

export const useSlashCommands = (client: ChatApi, value: string) => {
  const [wanted, setWanted] = useState(false)
  const catalog = useQuery({
    queryKey: ['chat', 'skills'],
    queryFn: () => client.skills().catch(() => EMPTY),
    enabled: wanted,
    staleTime: Infinity,
    retry: false,
    meta: { errorShownInline: true },
  })
  const items = useMemo(() => slashItems(catalog.data ?? EMPTY), [catalog.data])
  const commands = useMemo<PromptCommand[]>(
    () =>
      items.map((item) => ({
        label: item.name,
        value: `/${item.name}`,
        description: item.description || undefined,
        group: item.kind === 'command' ? 'Commands' : 'Skills',
        content: <SlashCommandRow item={item} />,
      })),
    [items],
  )
  return {
    commands,
    loading: wanted && catalog.isPending,
    emptyText: slashEmptyText(items.length, value),
    want: () => setWanted(true),
  }
}
