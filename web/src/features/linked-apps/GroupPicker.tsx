import { AppLink } from '../../patterns/AppLink'
import { Checkbox, Label } from '@keboola/design'
import { useState } from 'react'
import { ListSearch, StateView, matchesAllTerms } from '../../patterns'
import type { Group } from './api'
import { pluralize } from '../../patterns/pluralize'

const NOUN = { one: 'group', other: 'groups' }

export interface GroupPickerProps {
  groups: Group[]
  chosen: Set<string>
  disabled: boolean
  onChange: (chosen: Set<string>) => void
}

export function GroupPicker({ groups, chosen, disabled, onChange }: GroupPickerProps) {
  const [term, setTerm] = useState('')
  if (groups.length === 0)
    return (
      <StateView
        state="empty"
        message="No groups yet. Make one in Access, then grant it these apps."
        action={<AppLink href="/admin/groups">Open Access</AppLink>}
      />
    )
  const visible = term.trim()
    ? groups.filter((group) =>
        matchesAllTerms(
          [group.display_name || group.name, group.directory_name ?? '', group.name],
          term.trim(),
        ),
      )
    : groups
  const toggle = (id: string, on: boolean) => {
    const next = new Set(chosen)
    if (on) next.add(id)
    else next.delete(id)
    onChange(next)
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {groups.length > 6 && (
        <ListSearch count={groups.length} noun={NOUN} value={term} onChange={setTerm} />
      )}
      {visible.length === 0 ? (
        <StateView state="nothing_found" message="No group matches your search." />
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
          {visible.map((group) => (
            <li key={group.id} className="tw:flex tw:items-center tw:gap-2">
              <Checkbox
                id={`group-${group.id}`}
                checked={chosen.has(group.id)}
                disabled={disabled}
                onCheckedChange={(checked) => toggle(group.id, checked === true)}
              />
              <Label htmlFor={`group-${group.id}`}>
                {group.display_name || group.name}{' '}
                <span className="tw:text-xs tw:text-muted-foreground">
                  {pluralize(group.member_count, 'member')}
                </span>
              </Label>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
