import { FormGroup, Label } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useId, useState, type KeyboardEvent } from 'react'
import { peopleKeys, searchTerm, SEARCH_MIN_CHARS, type PersonRef } from '../api/people'
import { errorText } from '../format'
import { MUTED } from '../shell/StatusBadge'

export interface PersonPickerProps {
  value: PersonRef | null
  onChange: (person: PersonRef | null) => void
  search: (q: string) => Promise<PersonRef[]>
}

export function personChoiceText(person: PersonRef): string {
  const name = person.name || person.email || person.id
  return person.email && person.name ? `${name} (${person.email})` : name
}

export function PersonPicker({ value, onChange, search }: PersonPickerProps) {
  const inputId = useId()
  const listId = useId()
  const hintId = useId()
  const [text, setText] = useState(value ? personChoiceText(value) : '')
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const term = searchTerm(text)
  const results = useQuery({
    queryKey: peopleKeys.search(text),
    queryFn: () => search(text),
    enabled: open && term !== null,
  })
  const options = open && term !== null ? (results.data ?? []) : []
  const expanded = options.length > 0
  const optionId = (index: number) => `${listId}-option-${index}`

  useEffect(() => {
    if (!expanded) return
    const onEscape = (e: globalThis.KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      setOpen(false)
      setActive(-1)
    }
    window.addEventListener('keydown', onEscape, true)
    return () => window.removeEventListener('keydown', onEscape, true)
  }, [expanded])

  const choose = (person: PersonRef) => {
    onChange(person)
    setText(personChoiceText(person))
    setOpen(false)
    setActive(-1)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown' && options.length > 0) {
      e.preventDefault()
      setActive((i) => (i + 1) % options.length)
    } else if (e.key === 'ArrowUp' && options.length > 0) {
      e.preventDefault()
      setActive((i) => (i <= 0 ? options.length - 1 : i - 1))
    } else if (e.key === 'Enter' && options[active]) {
      e.preventDefault()
      choose(options[active])
    } else if (e.key === 'Escape') {
      setOpen(false)
      setActive(-1)
    }
  }

  const hint =
    term === null
      ? `Type at least ${SEARCH_MIN_CHARS} characters of a name or email.`
      : results.isError
        ? `Search failed: ${errorText(results.error)}`
        : open && results.isPending
          ? 'Searching…'
          : open && results.data && results.data.length === 0
            ? `No active person matches “${term}”.`
            : null

  return (
    <FormGroup>
      <Label htmlFor={inputId}>
        Person <Label.Required />
      </Label>
      <div className="tw:relative">
        <FormGroup.TextInput
          id={inputId}
          role="combobox"
          autoComplete="off"
          aria-autocomplete="list"
          aria-expanded={expanded}
          aria-controls={listId}
          aria-describedby={hintId}
          aria-activedescendant={expanded && active >= 0 ? optionId(active) : undefined}
          value={text}
          onValueChange={(next: string) => {
            setText(next)
            setOpen(true)
            setActive(-1)
            if (value) onChange(null)
          }}
          onKeyDown={onKeyDown}
        />
        <ul
          id={listId}
          role="listbox"
          aria-label="People"
          hidden={!expanded}
          className="tw:absolute tw:z-10 tw:mt-1 tw:w-full tw:list-none tw:m-0 tw:p-1 tw:bg-background tw:border tw:border-border tw:rounded-md tw:shadow-md"
        >
          {options.map((person, index) => (
            <li
              key={person.id}
              id={optionId(index)}
              role="option"
              aria-selected={index === active}
              className={
                'tw:flex tw:flex-col tw:px-2 tw:py-1 tw:rounded-md tw:cursor-pointer' +
                (index === active ? ' tw:bg-muted' : '')
              }
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => choose(person)}
            >
              <span>{person.name || person.email || person.id}</span>
              {person.email && person.name && (
                <span className={`${MUTED} tw:text-xs`}>{person.email}</span>
              )}
            </li>
          ))}
        </ul>
      </div>
      <span id={hintId} className={`${MUTED} tw:text-xs`} aria-live="polite">
        {value ? `Selected: ${personChoiceText(value)}` : hint}
      </span>
    </FormGroup>
  )
}
