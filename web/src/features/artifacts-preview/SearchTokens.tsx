import { Button, SearchInput } from '@keboola/design'
import { useEffect, useMemo, useState } from 'react'
import type { Facets, PreviewSearch } from './types'

export const MAX_SUGGESTIONS = 8
const MUTED = { color: 'var(--ds-text-secondary)' }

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
}

function tokenLabel(kind: Kind | 'label', value: string, facets?: Facets): string {
  if (kind === 'topic') return `#${value}`
  if (kind === 'owner') return facets?.owners.find((o) => o.user_id === value)?.name || value
  if (kind === 'agent') return facets?.agents.find((a) => a.agent_id === value)?.name || value
  return value
}

export function SearchTokens({ search, facets, onChange }: TokensProps) {
  const [draft, setDraft] = useState(search.q ?? '')
  useEffect(() => setDraft(search.q ?? ''), [search.q])
  const suggestions = useMemo(() => suggestionsFor(draft, facets), [draft, facets])

  const tokens: { kind: Kind | 'label'; value: string; key: keyof PreviewSearch }[] = []
  if (search.topic) tokens.push({ kind: 'topic', value: search.topic, key: 'topic' })
  if (search.owner) tokens.push({ kind: 'owner', value: search.owner, key: 'owner' })
  if (search.agent) tokens.push({ kind: 'agent', value: search.agent, key: 'agent' })
  if (search.label) tokens.push({ kind: 'label', value: search.label, key: 'label' })

  const pick = (s: Suggestion) => {
    setDraft('')
    onChange({ [s.kind]: s.value, q: undefined })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <div className="tw:relative">
        <SearchInput
          type="search"
          aria-label="Search artifacts"
          placeholder="Search artifacts, topics, people"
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
            className="tw:absolute tw:z-10 tw:mt-1 tw:w-full tw:rounded-md tw:border tw:p-1"
            style={{
              background: 'var(--ds-surface)',
              borderColor: 'var(--ds-border)',
              boxShadow: 'var(--ds-shadow-md)',
            }}
          >
            {GROUPS.map((group) => {
              const items = suggestions.filter((s) => s.group === group)
              if (items.length === 0) return null
              return (
                <div key={group} role="group" aria-label={group}>
                  <div className="tw:px-2 tw:pt-1 tw:text-xs tw:font-semibold" style={MUTED}>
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
                      className="tw:justify-start"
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
      {tokens.length > 0 && (
        <ul className="tw:flex tw:flex-wrap tw:gap-1.5" aria-label="Active filters">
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
      )}
    </div>
  )
}
