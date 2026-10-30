import { Button, Combobox, Label, Select } from '@keboola/design'
import { Search, User, Users } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { CopyValue } from '../../patterns/CopyValue'
import { formatTimestamp } from '../../patterns/timeFormat'
import { groupAudience } from '../artifact-detail/access'
import { KEYS, artifactDetailApi } from '../artifact-detail/api'
import {
  addPerson,
  reachChoices,
  type Person,
  type PersonHit,
  type Reach,
  type Reader,
} from './artifactReach'
import { LEVELS, type Row, type ShareGroup } from './model'

const C = {
  text: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textMuted: 'var(--ds-text-muted)',
  sunken: 'var(--ds-surface-sunken)',
} as const

const HEADING = 'tw:m-0 tw:mb-1.5 tw:text-xs tw:font-semibold'

export function usePeopleSearch(api: ApiClient, people: Person[], query: string) {
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [query])
  const hits = useQuery({
    queryKey: ['share-dialog', 'people', debounced],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/artifacts/people', {
        params: { query: { q: debounced } },
      } as never)
      if (error || !data) throw new Error('people')
      return ((data as { data?: PersonHit[] }).data ?? []) as PersonHit[]
    },
    enabled: debounced.length >= 2,
    staleTime: 30_000,
  })
  const listed = new Set(people.map((p) => p.id))
  return {
    debounced,
    searching: debounced.length >= 2 && hits.isPending,
    options: (hits.data ?? []).filter((h) => !listed.has(h.user_id)),
  }
}

export type AccessPick =
  | { kind: 'group'; id: string; group: ShareGroup }
  | { kind: 'person'; id: string; person: PersonHit }

export function AccessPicker({
  api,
  people,
  groups,
  query,
  onQueryChange,
  onPickGroup,
  onPickPerson,
}: {
  api: ApiClient
  people: Person[]
  groups: ShareGroup[]
  query: string
  onQueryChange: (next: string) => void
  onPickGroup: (group: ShareGroup) => void
  onPickPerson: (person: PersonHit) => void
}) {
  const [pickerKey, setPickerKey] = useState(0)
  const search = usePeopleSearch(api, people, query)
  const items: AccessPick[] = [
    ...groups.map((g) => ({ kind: 'group' as const, id: `g:${g.id}`, group: g })),
    ...search.options.map((p) => ({ kind: 'person' as const, id: `p:${p.user_id}`, person: p })),
  ]
  const typed = query.trim()
  return (
    <>
      <Label
        htmlFor="share-dialog-search"
        className={`${HEADING} tw:block`}
        style={{ color: C.textSecondary }}
      >
        Add people or groups
      </Label>
      <Combobox<AccessPick>
        key={pickerKey}
        id="share-dialog-search"
        prefix={<Search aria-hidden size={16} />}
        placeholder="Name, email or group"
        items={items}
        value={null}
        allowClear={false}
        filter={null}
        itemToStringLabel={(i) =>
          i.kind === 'group'
            ? i.group.is_everyone
              ? 'Everyone'
              : i.group.name
            : i.person.name || i.person.email
        }
        isItemEqualToValue={(a, b) => a.id === b.id}
        itemToIcon={(i) =>
          i.kind === 'group' ? <Users aria-hidden size={14} /> : <User aria-hidden size={14} />
        }
        itemToLabel={(i) =>
          i.kind === 'group' ? (
            i.group.is_everyone ? (
              <span className="tw:flex tw:flex-col">
                <span>Everyone</span>
                <span className="tw:text-xs" style={{ color: C.textMuted }}>
                  Every account, including people who join later
                </span>
              </span>
            ) : (
              <span className="tw:flex tw:flex-col">
                <span>{i.group.name}</span>
                <span className="tw:text-xs" style={{ color: C.textMuted }}>
                  Group
                </span>
              </span>
            )
          ) : (
            <span className="tw:flex tw:flex-col">
              <span>{i.person.name || i.person.email}</span>
              {i.person.name && (
                <span className="tw:text-xs" style={{ color: C.textMuted }}>
                  {i.person.email}
                </span>
              )}
            </span>
          )
        }
        empty={
          search.searching
            ? 'Searching…'
            : typed.length >= 2
              ? `No person or group matches “${typed}”.`
              : 'Type a name or email to find a person.'
        }
        onQueryChange={onQueryChange}
        onValueChange={(pick) => {
          if (!pick) return
          if (pick.kind === 'group') onPickGroup(pick.group)
          else onPickPerson(pick.person)
          onQueryChange('')
          setPickerKey((k) => k + 1)
        }}
      />
    </>
  )
}

export function PersonRows({
  people,
  onChange,
}: {
  people: Person[]
  onChange: (next: Person[]) => void
}) {
  return (
    <>
      {people.map((p) => (
        <li
          key={p.id}
          className="tw:grid tw:items-center tw:gap-x-3 tw:py-1.5"
          style={{ gridTemplateColumns: '32px minmax(0, 1fr) auto' }}
        >
          <span
            aria-hidden
            className="tw:flex tw:size-8 tw:items-center tw:justify-center tw:rounded-full tw:text-xs tw:font-semibold"
            style={{ background: C.sunken, color: C.textSecondary }}
          >
            {(p.name || p.email).slice(0, 1).toUpperCase()}
          </span>
          <span className="tw:flex tw:min-w-0 tw:flex-col">
            <span className="tw:truncate tw:text-sm tw:font-semibold" style={{ color: C.text }}>
              {p.name}
            </span>
            {p.name !== p.email && (
              <span className="tw:truncate tw:text-xs" style={{ color: C.textSecondary }}>
                {p.email}
              </span>
            )}
          </span>
          <span className="tw:flex tw:items-center tw:gap-1">
            <Select
              aria-label={`Access for ${p.name}`}
              items={LEVELS.map(([value, label]) => ({ value, label }))}
              value={p.level}
              onValueChange={(v) =>
                v && onChange(people.map((x) => (x.id === p.id ? { ...x, level: v } : x)))
              }
            />
            <Button
              type="button"
              size="small"
              variant="invisible"
              aria-label={`Remove ${p.name}`}
              onClick={() => onChange(people.filter((x) => x.id !== p.id))}
            >
              Remove
            </Button>
          </span>
        </li>
      ))}
    </>
  )
}

export function LinkSection({
  reach,
  onChange,
  instance,
  publicLinks,
  linkUrl,
}: {
  reach: Reach
  onChange: (next: Reach) => void
  instance?: string | null
  publicLinks: boolean
  linkUrl?: string | null
}) {
  const choices = reachChoices(instance, publicLinks || reach === 'public')
  const chosen = choices.find((c) => c.value === reach) ?? choices[0]
  return (
    <div className="tw:mt-5 tw:flex tw:flex-col tw:gap-2">
      <Label
        htmlFor="share-dialog-link"
        className={`${HEADING} tw:block`}
        style={{ color: C.textSecondary }}
      >
        General access
      </Label>
      <Select
        id="share-dialog-link"
        items={choices.map((c) => ({ value: c.value, label: c.title }))}
        value={reach}
        onValueChange={(v) => v && onChange(v as Reach)}
      />
      {chosen && (
        <p className="tw:m-0 tw:text-xs" style={{ color: C.textMuted }}>
          {chosen.description}
        </p>
      )}
      {linkUrl && <CopyValue label="Link" value={linkUrl} />}
    </div>
  )
}

export function OpenedBy({ api, artifactId }: { api: ApiClient; artifactId: string }) {
  const reads = useQuery({
    queryKey: ['share-dialog', 'reads', artifactId],
    queryFn: async () => {
      const { data, error } = await api.GET('/api/artifacts/{artifact_id}/reads', {
        params: { path: { artifact_id: artifactId } },
      } as never)
      if (error || !data) throw new Error('reads')
      return data as { readers?: Reader[]; summary?: { total?: number } }
    },
    retry: false,
  })
  if (reads.isPending || reads.isError) return null
  const readers = reads.data.readers ?? []
  const shown = readers.slice(0, 5)
  return (
    <div className="tw:mt-5">
      <p className={HEADING} style={{ color: C.textSecondary }}>
        Opened by
      </p>
      {readers.length === 0 ? (
        <p className="tw:m-0 tw:text-xs" style={{ color: C.textMuted }}>
          Nobody yet, or opens aren’t recorded. Turn recording on in Settings → Activity.
        </p>
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {shown.map((r, i) => (
            <li
              key={`${r.name}-${i}`}
              className="tw:flex tw:items-baseline tw:justify-between tw:gap-3 tw:text-sm"
            >
              <span className="tw:truncate" style={{ color: C.text }}>
                {r.name || 'Someone'}
              </span>
              <span className="tw:shrink-0 tw:text-xs" style={{ color: C.textMuted }}>
                {r.last_read_at ? formatTimestamp(r.last_read_at, { mode: 'relative' }) : ''}
              </span>
            </li>
          ))}
          {readers.length > shown.length && (
            <li className="tw:text-xs" style={{ color: C.textMuted }}>
              and {readers.length - shown.length} more
            </li>
          )}
        </ul>
      )}
    </div>
  )
}

export function useGroupAudiences(
  api: ApiClient,
  artifactId: string,
  enabled: boolean,
): Map<string, string> {
  const context = useQuery({
    queryKey: KEYS.context(artifactId),
    queryFn: () => artifactDetailApi(api).context(artifactId),
    enabled,
    retry: false,
  })
  const groups = context.data?.shared_groups
  return useMemo(
    () =>
      new Map(
        (groups ?? []).flatMap((g) => {
          const audience = groupAudience(g)
          return audience ? [[g.id, audience] as const] : []
        }),
      ),
    [groups],
  )
}

export function withAudience(row: Row, audiences: Map<string, string>): Row {
  const audience = row.kind === 'granted' && !row.meta ? audiences.get(row.id) : undefined
  return audience ? { ...row, meta: audience } : row
}
