import { DropdownMenu } from '@keboola/design'
import { Bell, BellRing } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { AppLink } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { toast } from '../../patterns/toast'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { WatchChannelDialog } from '../artifacts-filters/WatchChannelDialog'
import {
  initialChannel,
  NEW_CHANNEL,
  WATCH_CHANNEL_KEYS,
  watchChannelApi,
  watchErrorText,
  type WatchEvent,
} from '../artifacts-filters/watchChannelApi'

export type NotifyMode = 'every' | 'comments'
export type NotifyTarget = NotifyMode | 'off'

const MODE_EVENTS: Record<NotifyMode, WatchEvent[]> = {
  every: ['version', 'comment'],
  comments: ['comment'],
}

const CHOICES: { mode: NotifyTarget; title: string; detail: string }[] = [
  { mode: 'every', title: 'Every change', detail: 'New versions and new comments' },
  { mode: 'comments', title: 'Comments only', detail: 'New comments, not new versions' },
  { mode: 'off', title: 'Off', detail: 'No notes about changes' },
]

export function notifyMode(
  watches: readonly { events?: readonly string[] | null }[],
): NotifyMode | 'custom' | null {
  if (watches.length === 0) return null
  if (watches.some((w) => w.events?.includes('version'))) return 'every'
  if (watches.some((w) => w.events?.includes('comment'))) return 'comments'
  return 'custom'
}

export interface WatchChange {
  id: string
  channel: string
  from: string[]
  to: string[]
}

export function notifyChanges(
  watches: readonly { id: string; channel_id?: string | null; events?: readonly string[] | null }[],
  target: NotifyTarget,
): WatchChange[] {
  const seen = new Set<string>()
  const changes: WatchChange[] = []
  for (const w of watches) {
    if (!w.channel_id || seen.has(w.channel_id)) continue
    seen.add(w.channel_id)
    const from = [...(w.events ?? [])]
    const kept = from.filter((e) => e !== 'version' && e !== 'comment')
    const to = target === 'off' ? kept : [...kept, ...MODE_EVENTS[target]]
    const same = to.length === from.length && to.every((e) => from.includes(e))
    if (!same) changes.push({ id: w.id, channel: w.channel_id, from, to })
  }
  return changes
}

const FOLLOWS_KEY = ['artifact-viewer', 'follows'] as const

export function NotifyControl({
  api,
  artifact,
  followsOn,
  canManage,
  agentProfiles,
}: {
  api: ApiClient
  artifact: { id: string; title: string }
  followsOn: boolean
  canManage: boolean
  agentProfiles: boolean
}) {
  const queryClient = useQueryClient()
  const [menuOpen, setMenuOpen] = useState(false)
  const [setup, setSetup] = useState<WatchEvent[] | null>(null)
  const detail = artifactDetailApi(api)
  const channelsApi = watchChannelApi(api)
  const watches = useQuery({
    queryKey: DETAIL_KEYS.watches(artifact.id),
    queryFn: () => detail.watches(artifact.id),
    retry: false,
  })
  const follows = useQuery({
    queryKey: FOLLOWS_KEY,
    queryFn: () => unwrap(api.GET('/api/me/artifact-follows')),
    enabled: followsOn,
    retry: false,
  })
  const channels = useQuery({
    queryKey: WATCH_CHANNEL_KEYS.channels,
    queryFn: channelsApi.channels,
    enabled: menuOpen,
    retry: false,
  })
  const own = watches.data ?? []
  const mode = notifyMode(own.filter((w) => w.channel_id))
  const following = !!follows.data?.follows.some((f) => f.artifact_id === artifact.id)
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: DETAIL_KEYS.watches(artifact.id) }),
      queryClient.invalidateQueries({ queryKey: FOLLOWS_KEY }),
    ])

  const choose = useMutation({
    mutationFn: async (next: NotifyTarget): Promise<string | null> => {
      const done =
        next === 'off'
          ? 'Stopped following'
          : next === 'every'
            ? 'Following every change'
            : 'Following new comments only'
      const reachable = own.filter((w) => w.channel_id)
      if (reachable.length > 0) {
        for (const change of notifyChanges(reachable, next)) {
          await detail.unwatch(artifact.id, change.id)
          if (change.to.length === 0) continue
          try {
            await channelsApi.watch(artifact.id, change.channel, change.to as WatchEvent[])
          } catch (error) {
            await channelsApi
              .watch(artifact.id, change.channel, change.from as WatchEvent[])
              .catch(() => undefined)
            throw error
          }
        }
        return done
      }
      if (next === 'off') return null
      const known = channels.data ?? (await channelsApi.channels())
      const picked = initialChannel(known.data ?? [], known.default_channel_id, new Set())
      if (picked === NEW_CHANNEL) {
        setSetup(MODE_EVENTS[next])
        return null
      }
      await channelsApi.watch(artifact.id, picked, MODE_EVENTS[next])
      return done
    },
    onSuccess: (message) => {
      if (message) toast.success(message)
      void refresh()
    },
    onError: (e) => toast.error(watchErrorText(e, 'Could not change what you follow')),
  })

  const digest = useMutation({
    mutationFn: async () => {
      if (following) {
        await unwrap(
          api.DELETE('/api/me/artifact-follows/{artifact_id}', {
            params: { path: { artifact_id: artifact.id } },
          }),
        )
        return 'Removed from your daily digest'
      }
      await unwrap(api.POST('/api/me/artifact-follows', { body: { artifact: artifact.id } }))
      return 'Added to your daily digest'
    },
    onSuccess: (message) => {
      toast.success(message)
      void refresh()
    },
    onError: (e) => toast.error(watchErrorText(e, 'Could not change your daily digest')),
  })

  const on = mode !== null || following
  const state =
    mode === 'every'
      ? 'every change'
      : mode === 'comments'
        ? 'comments only'
        : mode === 'custom'
          ? 'other changes'
          : 'daily digest'
  const busy = choose.isPending || digest.isPending
  const Icon = on ? BellRing : Bell
  return (
    <>
      <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
        <DropdownMenu.Trigger asChild>
          <IconButton
            label={on ? `Following: ${state}` : 'Follow'}
            tooltip={on ? `Following: ${state}` : 'Follow to get notified when this changes'}
            tooltipPlacement="bottom"
            variant="invisible"
            size="icon-sm"
            aria-busy={busy || undefined}
            className="record-bar__panel"
          >
            <Icon aria-hidden size={16} />
          </IconButton>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end">
          <DropdownMenu.Label>Notify me about</DropdownMenu.Label>
          <DropdownMenu.RadioGroup
            value={mode === 'every' || mode === 'comments' ? mode : 'off'}
            onValueChange={(next: string) => {
              const choice = CHOICES.find((c) => c.mode === next)
              if (choice) choose.mutate(choice.mode)
            }}
          >
            {CHOICES.map((choice) => (
              <DropdownMenu.RadioItem
                key={choice.mode}
                value={choice.mode}
                indicator="check"
                closeOnSelect
                disabled={busy || watches.isPending}
              >
                <span className="tw:flex tw:flex-col tw:gap-0.5 tw:py-0.5">
                  <span>{choice.title}</span>
                  <span className="tw:text-xs tw:text-muted-foreground">{choice.detail}</span>
                </span>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
          {followsOn && (
            <>
              <DropdownMenu.Separator />
              <DropdownMenu.CheckboxItem
                checked={following}
                disabled={busy || follows.isPending}
                onCheckedChange={() => digest.mutate()}
              >
                <span className="tw:flex tw:flex-col tw:gap-0.5 tw:py-0.5">
                  <span>Daily digest</span>
                  <span className="tw:text-xs tw:text-muted-foreground">
                    One summary a day of what changed
                  </span>
                </span>
              </DropdownMenu.CheckboxItem>
            </>
          )}
          <DropdownMenu.Separator />
          <DropdownMenu.Item asChild>
            <AppLink href="/me/artifact-watches">Notification settings</AppLink>
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu>
      {setup && (
        <WatchChannelDialog
          open
          quick
          events={setup}
          onOpenChange={(open) => !open && setSetup(null)}
          client={api}
          agentProfiles={agentProfiles}
          canManage={canManage}
          artifact={artifact}
          onWatched={() => {
            toast.success('Following')
            void refresh()
          }}
        />
      )}
    </>
  )
}
