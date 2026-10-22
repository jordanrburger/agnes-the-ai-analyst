import { Button, Combobox, Label, RadioGroup, Select } from '@keboola/design'
import { Search, User } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { CopyValue } from '../../patterns/CopyValue'
import { formatTimestamp } from '../../patterns/timeFormat'
import {
  addPerson,
  reachChoices,
  type Person,
  type PersonHit,
  type Reach,
  type Reader,
} from './artifactReach'
import { LEVELS } from './model'

const C = {
  text: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textMuted: 'var(--ds-text-muted)',
  sunken: 'var(--ds-surface-sunken)',
} as const

const HEADING = 'tw:m-0 tw:mb-1.5 tw:text-xs tw:font-semibold'

export function PeopleSection({
  api,
  people,
  onChange,
}: {
  api: ApiClient
  people: Person[]
  onChange: (next: Person[]) => void
}) {
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [pickerKey, setPickerKey] = useState(0)
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 250)
    return () => window.clearTimeout(t)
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
  const options = (hits.data ?? []).filter((h) => !listed.has(h.user_id))
  return (
    <div className="tw:mt-5">
      <Label
        htmlFor="share-dialog-people"
        className={`${HEADING} tw:block`}
        style={{ color: C.textSecondary }}
      >
        People
      </Label>
      <Combobox<PersonHit>
        key={pickerKey}
        id="share-dialog-people"
        variant="primary"
        prefix={<Search aria-hidden size={16} />}
        placeholder="Add a person by name or email"
        items={options}
        value={null}
        allowClear={false}
        filter={null}
        itemToStringLabel={(p) => p.name || p.email}
        isItemEqualToValue={(a, b) => a.user_id === b.user_id}
        itemToIcon={() => <User aria-hidden size={14} />}
        itemToLabel={(p) => (
          <span className="tw:flex tw:flex-col">
            <span>{p.name || p.email}</span>
            {p.name && (
              <span className="tw:text-xs" style={{ color: C.textMuted }}>
                {p.email}
              </span>
            )}
          </span>
        )}
        empty={
          debounced.length < 2
            ? 'Type at least two letters.'
            : hits.isPending
              ? 'Searching…'
              : `Nobody matches “${debounced}”.`
        }
        onQueryChange={setQuery}
        onValueChange={(hit) => {
          if (!hit) return
          onChange(addPerson(people, hit))
          setQuery('')
          setPickerKey((k) => k + 1)
        }}
      />
      {people.length > 0 && (
        <ul className="tw:m-0 tw:mt-2 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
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
                  sizing="small"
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
        </ul>
      )}
    </div>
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
  return (
    <div className="tw:mt-5 tw:flex tw:flex-col tw:gap-2">
      <p id="share-dialog-link" className={HEADING} style={{ color: C.textSecondary }}>
        Who can open the link
      </p>
      <RadioGroup<Reach>
        variant="radio-block"
        aria-labelledby="share-dialog-link"
        value={reach}
        onValueChange={onChange}
      >
        {choices.map((c) => (
          <RadioGroup.Item key={c.value} value={c.value} description={c.description}>
            {c.title}
          </RadioGroup.Item>
        ))}
      </RadioGroup>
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
          Nobody yet, or opens aren’t recorded. Turn recording on under Settings → Access analytics.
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
