import { Combobox } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

export interface PersonOption {
  id: string
  email: string
  name?: string | null
}

export interface PersonInvite {
  domains: readonly string[]
  label?: (email: string) => string
  onInvite: (email: string) => void
}

export interface PersonPickerProps {
  id: string
  search: (term: string) => Promise<PersonOption[]>
  source: string
  onChange: (person: PersonOption | null) => void
  value?: PersonOption | null
  taken?: (person: PersonOption) => string | null
  invite?: PersonInvite
  placeholder?: string
  'aria-label'?: string
  nobodyMatches?: string
  disabled?: boolean
  browse?: boolean
}

type Choice = { kind: 'person'; person: PersonOption } | { kind: 'invite'; email: string }

const PERSON_SEARCH_MIN_CHARS = 2
const SETTLE_MS = 250
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/

export function personLabel(person: PersonOption): string {
  return person.name?.trim() || person.email
}

export function invitableEmail(typed: string, domains: readonly string[]): string | null {
  const text = typed.trim()
  if (!text) return null
  const email = !text.includes('@') && domains.length === 1 ? `${text}@${domains[0]}` : text
  if (!EMAIL.test(email)) return null
  if (domains.length === 0) return email
  const domain = email.slice(email.lastIndexOf('@') + 1).toLowerCase()
  return domains.some((allowed) => allowed.toLowerCase() === domain) ? email : null
}

export function PersonPicker({
  id,
  search,
  source,
  onChange,
  value = null,
  taken,
  invite,
  placeholder = 'Search people by name or email',
  'aria-label': ariaLabel,
  nobodyMatches = 'Nobody matches.',
  disabled,
  browse = false,
}: PersonPickerProps) {
  const minChars = browse ? 0 : PERSON_SEARCH_MIN_CHARS
  const [typed, setTyped] = useState('')
  const [term, setTerm] = useState('')
  const [pickKey, setPickKey] = useState(0)
  useEffect(() => {
    const timer = window.setTimeout(() => setTerm(typed.trim()), SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [typed])

  const current = term === typed.trim()
  const query = useQuery({
    queryKey: ['person-picker', source, term],
    queryFn: () => search(term),
    enabled: term.length >= minChars,
  })
  const settled = current && query.isSuccess && !query.isPlaceholderData
  const failed = current && query.isError
  const people = settled ? query.data : []
  const items: Choice[] = people.map((person) => ({ kind: 'person', person }))
  const selected: Choice | null = value ? { kind: 'person', person: value } : null

  const empty = failed
    ? 'The search failed. Try again.'
    : typed.trim().length < minChars
      ? `Type at least ${PERSON_SEARCH_MIN_CHARS} letters of a name or email.`
      : settled
        ? nobodyMatches
        : 'Searching…'

  const inviteLabel = invite?.label ?? ((email: string) => `Invite ${email}`)

  return (
    <Combobox<Choice>
      key={pickKey}
      id={id}
      aria-label={ariaLabel}
      placeholder={placeholder}
      disabled={disabled}
      items={items}
      value={selected}
      filter={null}
      isLoading={typed.trim().length >= minChars && !settled && !failed}
      itemToStringLabel={(choice) =>
        choice.kind === 'person' ? personLabel(choice.person) : choice.email
      }
      isItemEqualToValue={(a, b) =>
        a.kind === 'person' && b.kind === 'person' ? a.person.id === b.person.id : false
      }
      itemToDisabled={(choice) => choice.kind === 'person' && Boolean(taken?.(choice.person))}
      itemToLabel={(choice) => {
        if (choice.kind === 'invite') return inviteLabel(choice.email)
        const reason = taken?.(choice.person)
        const label = personLabel(choice.person)
        return (
          <span className="tw:flex tw:flex-col">
            <span>{label}</span>
            {label !== choice.person.email || reason ? (
              <span className="tw:text-xs tw:text-muted-foreground">
                {[label !== choice.person.email ? choice.person.email : null, reason]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            ) : null}
          </span>
        )
      }}
      allowCreate={Boolean(invite)}
      canCreate={(query) =>
        Boolean(invite) &&
        (settled || failed) &&
        people.length === 0 &&
        invitableEmail(query, invite?.domains ?? []) !== null
      }
      queryToCreateLabel={(query) =>
        inviteLabel(invitableEmail(query, invite?.domains ?? []) ?? query)
      }
      queryToCreateValue={(query) => ({
        kind: 'invite',
        email: invitableEmail(query, invite?.domains ?? []) ?? query.trim(),
      })}
      empty={empty}
      onQueryChange={setTyped}
      onOpenChangeComplete={(open) => {
        if (open && query.isError) void query.refetch()
      }}
      onValueChange={(choice) => {
        if (choice?.kind === 'invite') {
          invite?.onInvite(choice.email)
          setPickKey((key) => key + 1)
          return
        }
        onChange(choice?.person ?? null)
      }}
    />
  )
}
