import { Checkbox, Label, ToggleGroup } from '@keboola/design'
import { useId, useState } from 'react'
import { ListSearch, StateView, matchesAllTerms } from '../../patterns'
import type { Group } from './api'
import type { Requirement } from './draft'

const NOUN = { one: 'group', other: 'groups' }

export interface GroupPickerProps {
  groups: Group[]
  chosen: Record<string, Requirement>
  disabled: boolean
  onChange: (chosen: Record<string, Requirement>) => void
}

export function GroupPicker({ groups, chosen, disabled, onChange }: GroupPickerProps) {
  const [term, setTerm] = useState('')
  const idPrefix = useId()
  if (groups.length === 0)
    return (
      <StateView
        state="empty"
        message="No groups yet. Make one in Access, then share this package with it."
        action={<a href="/admin/groups">Open Access</a>}
      />
    )
  const visible = term.trim()
    ? groups.filter((group) => matchesAllTerms(group.name, term.trim()))
    : groups
  const set = (id: string, requirement: Requirement | null) => {
    const next = { ...chosen }
    if (requirement) next[id] = requirement
    else delete next[id]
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
          {visible.map((group) => {
            const requirement = chosen[group.id]
            return (
              <li
                key={group.id}
                className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2"
              >
                <span className="tw:flex tw:items-center tw:gap-2">
                  <Checkbox
                    id={`${idPrefix}-${group.id}`}
                    checked={Boolean(requirement)}
                    disabled={disabled}
                    onCheckedChange={(checked) =>
                      set(group.id, checked === true ? 'available' : null)
                    }
                  />
                  <Label htmlFor={`${idPrefix}-${group.id}`}>
                    {group.name}{' '}
                    <span className="tw:text-xs tw:text-muted-foreground">
                      {group.member_count} {group.member_count === 1 ? 'member' : 'members'}
                    </span>
                  </Label>
                </span>
                <ToggleGroup
                  type="single"
                  size="small"
                  aria-label={`How ${group.name} gets this package`}
                  aria-hidden={!requirement}
                  style={requirement ? undefined : { visibility: 'hidden' }}
                  value={requirement ?? ''}
                  disabled={disabled || !requirement}
                  onValueChange={(value) => value && set(group.id, value as Requirement)}
                >
                  <ToggleGroup.Item value="available">Optional</ToggleGroup.Item>
                  <ToggleGroup.Item value="required">Automatic</ToggleGroup.Item>
                </ToggleGroup>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
