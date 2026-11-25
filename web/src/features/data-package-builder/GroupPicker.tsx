import { AppLink } from '../../patterns/AppLink'
import { Checkbox, Label } from '@keboola/design'
import { useId, useState } from 'react'
import { ListSearch, StateView, TIER_LABEL, matchesAllTerms } from '../../patterns'
import type { Group } from './api'
import type { Requirement } from './draft'
import { Segmented } from '../../patterns/Segmented'
import { OriginBadge } from '../admin-access/OriginBadge'
import type { GroupOrigin } from '../admin-access/groups'
import { pluralize } from '../../patterns/pluralize'

const NOUN = { one: 'group', other: 'groups' }

export interface GroupPickerProps {
  groups: (Pick<Group, 'id' | 'name' | 'member_count'> &
    GroupOrigin & {
      display_name?: string | null
      directory_name?: string | null
    })[]
  chosen: Record<string, Requirement>
  disabled: boolean
  onChange: (chosen: Record<string, Requirement>) => void
  tiered?: boolean
  subject?: string
}

export function GroupPicker({
  groups,
  chosen,
  disabled,
  onChange,
  tiered = true,
  subject = 'this package',
}: GroupPickerProps) {
  const [term, setTerm] = useState('')
  const idPrefix = useId()
  if (groups.length === 0)
    return (
      <StateView
        state="empty"
        message={`No groups yet. Make one in Access, then share ${subject} with it.`}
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
                    {group.display_name || group.name}{' '}
                    <span className="tw:text-xs tw:text-muted-foreground">
                      {pluralize(group.member_count, 'member')}
                    </span>
                  </Label>
                  <OriginBadge group={group} />
                </span>
                {tiered && (
                  <Segmented
                    type="single"
                    size="small"
                    aria-label={`How ${group.display_name || group.name} gets ${subject}`}
                    aria-hidden={!requirement}
                    style={requirement ? undefined : { visibility: 'hidden' }}
                    value={requirement ?? ''}
                    disabled={disabled || !requirement}
                    onValueChange={(value) => value && set(group.id, value as Requirement)}
                  >
                    <Segmented.Item value="available">{TIER_LABEL.available}</Segmented.Item>
                    <Segmented.Item value="required">{TIER_LABEL.required}</Segmented.Item>
                  </Segmented>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
