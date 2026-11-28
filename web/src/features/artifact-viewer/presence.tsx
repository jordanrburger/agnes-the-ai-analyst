import { Button } from '@keboola/design'
import { DropdownMenu } from '../../patterns/DropdownMenu'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import type { components } from '../../api/schema'
import { humanError } from '../../api/errorMessages'
import { PersonAvatar, type NoteItem } from '../../patterns'
import { toast } from '../../patterns/toast'

export type Roster = components['schemas']['ArtifactPresenceRoster']

export const PRESENCE_EVERY_MS = 10_000
export const HEAD_EVERY_MS = 30_000
export const BACKOFF_MAX_MS = 300_000

function transient(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status === 429 || error.status >= 500
}

function useVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden')
  useEffect(() => {
    const on = () => setVisible(document.visibilityState !== 'hidden')
    document.addEventListener('visibilitychange', on)
    return () => document.removeEventListener('visibilitychange', on)
  }, [])
  return visible
}

export function presenceKey(
  id: string,
  context: string,
  version: number | null,
  page: string | null,
) {
  return ['artifact-viewer', id, 'presence', context, version, page] as const
}

export function usePresence(
  api: ApiClient,
  id: string,
  context: string,
  version: number | null,
  page: string | null,
  enabled: boolean,
) {
  const visible = useVisible()
  const queryClient = useQueryClient()
  const key = useMemo(() => presenceKey(id, context, version, page), [id, context, version, page])
  const failures = useRef(0)
  const roster = useQuery<Roster>({
    queryKey: key,
    enabled: enabled && version !== null,
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchInterval: (query) => {
      if (!visible) return false
      const error = query.state.error
      if (error)
        return transient(error)
          ? Math.min(HEAD_EVERY_MS * 2 ** failures.current, BACKOFF_MAX_MS)
          : false
      return query.state.data?.enabled === false ? HEAD_EVERY_MS : PRESENCE_EVERY_MS
    },
    refetchOnWindowFocus: true,
    queryFn: async ({ signal }) => {
      try {
        const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/presence', {
          params: {
            path: { artifact_id: id },
            query: { version: version!, ...(page ? { page_id: page } : {}) },
          },
          signal,
        } as never)
        if (error || !response.ok) throw new ApiError('presence', response.status)
        failures.current = 0
        return data as unknown as Roster
      } catch (failure) {
        failures.current += 1
        throw failure
      }
    },
  })
  useEffect(
    () => () => {
      void queryClient.cancelQueries({ queryKey: key })
      queryClient.removeQueries({ queryKey: key })
    },
    [queryClient, key],
  )
  const choose = useMutation({
    mutationFn: async (visibility: 'visible' | 'hidden') => {
      const { error, response } = await api.PUT('/api/me/artifact-live-cursors', {
        body: { visibility },
      } as never)
      if (error || !response.ok) throw new ApiError('live cursors', response.status)
      return visibility
    },
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (visibility) => {
      queryClient.setQueryData<Roster>(key, (prev) => (prev ? { ...prev, visibility } : prev))
      void queryClient.invalidateQueries({ queryKey: key })
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const data = enabled && !roster.isError && roster.data?.enabled ? roster.data : null
  return {
    roster: data,
    head: enabled && !roster.isError ? (roster.data?.head_version ?? null) : null,
    choose: (v: 'visible' | 'hidden') => choose.mutate(v),
    busy: choose.isPending,
  }
}

export type PresenceState = ReturnType<typeof usePresence>

export function ReadingNow({ presence }: { presence: PresenceState }) {
  const roster = presence.roster
  if (!roster || roster.count < 1) return null
  const people = roster.people.slice(0, 50)
  const shown = people.slice(0, 3)
  const label = `${roster.count} reading now`
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small" aria-label={label}>
          {shown.map((p) => (
            <PersonAvatar key={p.u} user={{ name: p.name, email: p.u }} size={20} aria-hidden />
          ))}
          <span className="record-bar__label">{label}</span>
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {people.length === 0 ? (
          <DropdownMenu.Label>No one has chosen to be shown.</DropdownMenu.Label>
        ) : (
          people.map((p) => <DropdownMenu.Label key={p.u}>{p.name}</DropdownMenu.Label>)
        )}
        <DropdownMenu.Separator />
        <DropdownMenu.Item
          disabled={presence.busy}
          onSelect={() => presence.choose(roster.visibility === 'visible' ? 'hidden' : 'visible')}
        >
          {roster.visibility === 'visible' ? 'Hide my cursor' : 'Show my cursor'}
        </DropdownMenu.Item>
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

export function cursorItems(presence: PresenceState): NoteItem[] {
  if (presence.roster?.visibility !== 'unset') return []
  return [
    {
      id: 'cursor-choice',
      tone: 'neutral',
      title: 'Show your cursor and name to others reading the same page?',
      detail: 'This applies to every artifact you open.',
      action: { label: 'Show my cursor', onClick: () => presence.choose('visible') },
      secondary: { label: 'Hide my cursor', onClick: () => presence.choose('hidden') },
    },
  ]
}
