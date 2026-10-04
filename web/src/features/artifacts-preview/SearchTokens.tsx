import { Button, SearchInput } from '@keboola/design'
import { useEffect, useMemo, useState, type Ref } from 'react'
import { RADIUS, SPACE, T, TYPE } from './styles'
import type { Facets, PreviewSearch } from './types'

export const MAX_SUGGESTIONS = 8

type Kind = 'topic' | 'owner' | 'agent'

interface Suggestion {
  kind: Kind
  value: string
  label: string
  group: 'Topics' | 'People' | 'Agents'
}

const GROUPS: Suggestion['group'][] = ['Topics', 'People', 'Agents']

export function suggestionsFor(term: string, facets: Facets | undefined): Suggestion[] {
  const needle = term.trim().toLowerCase()
  if (!needle || !facets) return []
  const all: Suggestion[] = [
    ...facets.topics.map((t) => ({
      kind: 'topic' as const,
      value: t.topic,
      label: `#${t.topic}`,
      group: 'Topics' as const,
    })),
    ...facets.owners.map((o) => ({
      kind: 'owner' as const,
      value: o.user_id,
      label: o.name || o.user_id,
      group: 'People' as const,
    })),
    ...facets.agents.map((a) => ({
      kind: 'agent' as const,
      value: a.agent_id,
      label: a.name || a.agent_id,
      group: 'Agents' as const,
    })),
  ]
  return all.filter((s) => s.label.toLowerCase().includes(needle)).slice(0, MAX_SUGGESTIONS)
}

interface TokensProps {
  search: PreviewSearch
  facets?: Facets
  onChange: (patch: Partial<PreviewSearch>) => void
  inputRef?: Ref<HTMLInputElement>
}

function tokenLabel(kind: Kind | 'label', value: string, facets?: Facets): string {
  if (kind === 'topic') return `#${value}`
  if (kind === 'owner') return facets?.owners.find((o) => o.user_id === value)?.name || value
  if (kind === 'agent') return facets?.agents.find((a) => a.agent_id === value)?.name || value
  return value
}

export function SearchTokens({ search, facets, onChange, inputRef }: TokensProps) {
  const [draft, setDraft] = useState(search.q ?? '')
  useEffect(() => setDraft(search.q ?? ''), [search.q])
  const suggestions = useMemo(() => suggestionsFor(draft, facets), [draft, facets])

  const pick = (s: Suggestion) => {
    setDraft('')
    onChange({ [s.kind]: s.value, q: undefined })
  }

  return (
    <div style={{ position: 'relative', flex: 1, minWidth: 160 }}>
      <SearchInput
        ref={inputRef}
        type="search"
        aria-label="Search artifacts"
        placeholder="Search titles, topics, people, agents"
        autoComplete="off"
        value={draft}
        disableDebounce
        allowClear
        onValueChange={(value) => {
          setDraft(value)
          if (value === '' && search.q) onChange({ q: undefined })
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') onChange({ q: draft.trim() || undefined })
        }}
      />
      {suggestions.length > 0 && (
        <div
          role="listbox"
          aria-label="Suggestions"
          style={{
            position: 'absolute',
            zIndex: 10,
            marginTop: SPACE.xs,
            width: '100%',
            padding: SPACE.xs,
            background: T.surface,
            border: `1px solid ${T.border}`,
            borderRadius: RADIUS.item,
            boxShadow: T.shadowMd,
          }}
        >
          {GROUPS.map((group) => {
            const items = suggestions.filter((s) => s.group === group)
            if (items.length === 0) return null
            return (
              <div key={group} role="group" aria-label={group}>
                <div style={{ ...TYPE.sectionLabel, padding: `${SPACE.xs}px ${SPACE.sm}px 0` }}>
                  {group}
                </div>
                {items.map((s) => (
                  <Button
                    key={`${s.kind}:${s.value}`}
                    type="button"
                    role="option"
                    aria-selected={false}
                    variant="invisible"
                    size="small"
                    block
                    style={{ justifyContent: 'flex-start' }}
                    onClick={() => pick(s)}
                  >
                    {s.label}
                  </Button>
                ))}
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
}

export function activeTokens(search: PreviewSearch) {
  const tokens: { kind: Kind | 'label'; value: string; key: keyof PreviewSearch }[] = []
  if (search.topic) tokens.push({ kind: 'topic', value: search.topic, key: 'topic' })
  if (search.owner) tokens.push({ kind: 'owner', value: search.owner, key: 'owner' })
  if (search.agent) tokens.push({ kind: 'agent', value: search.agent, key: 'agent' })
  if (search.label) tokens.push({ kind: 'label', value: search.label, key: 'label' })
  return tokens
}

export function FilterTokens({ search, facets, onChange }: TokensProps) {
  const tokens = activeTokens(search)
  if (tokens.length === 0) return null
  return (
    <ul
      aria-label="Active filters"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: SPACE.sm,
        margin: 0,
        padding: 0,
        listStyle: 'none',
      }}
    >
      {tokens.map((t) => {
        const label = tokenLabel(t.kind, t.value, facets)
        return (
          <li key={t.key}>
            <Button
              type="button"
              variant="outline"
              size="small"
              aria-label={`Remove ${t.kind} filter ${label}`}
              onClick={() => onChange({ [t.key]: undefined })}
            >
              {label} <span aria-hidden="true">×</span>
            </Button>
          </li>
        )
      })}
    </ul>
  )
}
