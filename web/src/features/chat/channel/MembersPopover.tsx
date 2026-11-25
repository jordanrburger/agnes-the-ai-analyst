import { Button, Popover, TextInput } from '@keboola/design'
import { PersonAvatar } from '../../../patterns/PersonAvatar'
import { useState } from 'react'
import { AppLink } from '../../../patterns'
import type { ChannelMember } from '../../channels/api'
import {
  FILTER_AFTER,
  filterRows,
  memberRows,
  membersAriaLabel,
  membersLabel,
  rowDetail,
  rowTitle,
} from './members'

const AVATARS_SHOWN = 4

export const MembersPopover = ({
  members,
  viewerId,
  addHref,
  onOpen,
}: {
  members: readonly ChannelMember[]
  viewerId: string | null
  addHref: string | null
  onOpen: () => void
}) => {
  const [query, setQuery] = useState('')
  if (members.length === 0) return null
  const rows = memberRows(members, viewerId)
  const filterable = rows.length > FILTER_AFTER
  const shown = filterable ? filterRows(rows, query) : rows
  return (
    <Popover
      onOpenChange={(open) => {
        if (open) onOpen()
        else setQuery('')
      }}
    >
      <Popover.Trigger asChild>
        <Button variant="invisible" size="small" aria-label={membersAriaLabel(rows)}>
          <span className="tw:flex tw:items-center">
            {rows.slice(0, AVATARS_SHOWN).map((row, index) => (
              <span key={row.member.user_id} style={{ marginInlineStart: index === 0 ? 0 : -4 }}>
                <PersonAvatar
                  aria-hidden
                  size={20}
                  user={{ name: row.name, email: row.member.email ?? undefined }}
                />
              </span>
            ))}
          </span>
          <span>{membersLabel(rows)}</span>
        </Button>
      </Popover.Trigger>
      <Popover.Content align="start" aria-label="People in this channel" className="tw:w-80">
        <div className="tw:flex tw:flex-col tw:gap-2">
          {filterable && (
            <TextInput
              aria-label="Filter people"
              placeholder="Filter people"
              autoComplete="off"
              value={query}
              onValueChange={setQuery}
            />
          )}
          <ul className="tw:m-0 tw:flex tw:max-h-64 tw:list-none tw:flex-col tw:gap-2 tw:overflow-y-auto tw:p-0">
            {shown.map((row) => (
              <li key={row.member.user_id} className="tw:flex tw:items-center tw:gap-2">
                <PersonAvatar
                  aria-hidden
                  size={28}
                  user={{ name: row.name, email: row.member.email ?? undefined }}
                />
                <span className="tw:flex tw:min-w-0 tw:flex-col">
                  <span className="tw:truncate tw:text-sm tw:font-medium" title={rowTitle(row)}>
                    {rowTitle(row)}
                  </span>
                  <span
                    className="tw:truncate tw:text-xs tw:text-muted-foreground"
                    title={rowDetail(row)}
                  >
                    {rowDetail(row)}
                  </span>
                </span>
              </li>
            ))}
          </ul>
          {addHref && (
            <AppLink href={addHref} className="tw:text-sm tw:text-primary">
              Add people
            </AppLink>
          )}
        </div>
      </Popover.Content>
    </Popover>
  )
}
