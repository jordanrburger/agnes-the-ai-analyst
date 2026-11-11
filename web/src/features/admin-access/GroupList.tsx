import { Badge, Button, Tooltip, TooltipProvider } from '@keboola/design'
import { Plus } from '@keboola/design/icons'
import type { MouseEvent, ReactNode } from 'react'
import { ListRow, StateView, matchesAllTerms } from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import type { OverviewGroup } from './api'
import { OWNED_TERM, listOriginLabel, membersText, orderedGroups, ownedLabel } from './groups'
import { groupHref, groupName } from './model'
import { pluralize } from '../../patterns/pluralize'

export interface GroupListProps {
  groups: OverviewGroup[] | undefined
  accountTotal: number
  grants: (group: OverviewGroup) => number
  withMember: ReadonlySet<string>
  waiting: (groupId: string) => number
  openId: string | null
  term: string
  onTerm: (term: string) => void
  onOpen: (groupId: string) => void
  onNew: () => void
  phone: boolean
  pending: boolean
  failed: string | undefined
  notice?: ReactNode
}

export function GroupList({
  groups,
  accountTotal,
  grants,
  withMember,
  waiting,
  openId,
  term,
  onTerm,
  onOpen,
  onNew,
  phone,
  pending,
  failed,
  notice,
}: GroupListProps) {
  const ordered = orderedGroups(groups ?? [])
  const shown = term.trim()
    ? ordered.filter(
        (g) =>
          withMember.has(g.id) ||
          matchesAllTerms(`${groupName(g)} ${g.description ?? ''}`, term.trim()),
      )
    : ordered
  return (
    <div className="split-view__list">
      <ListPaneHeader
        title="Groups"
        phone={phone}
        actions={
          <Button variant="invisible" aria-label="New group" onClick={onNew}>
            <Plus aria-hidden size={16} />
          </Button>
        }
        search={
          ordered.length > 6 || term !== ''
            ? {
                label: 'Search groups',
                placeholder: 'Search groups…',
                value: term,
                onChange: onTerm,
              }
            : undefined
        }
      />
      {notice}
      <div className="split-view__rows">
        {pending ? (
          <StateView state="loading" message="Loading groups" />
        ) : failed ? (
          <StateView state="failed" message={failed} />
        ) : shown.length === 0 ? (
          <StateView state="nothing_found" message="No group matches your search." />
        ) : (
          shown.map((group) => {
            const n = waiting(group.id)
            const origin = listOriginLabel(group)
            const owner = ownedLabel(group)
            return (
              <ListRow
                key={group.id}
                href={groupHref(group.id)}
                onClick={(event: MouseEvent<HTMLAnchorElement>) => {
                  if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
                  event.preventDefault()
                  onOpen(group.id)
                }}
                selected={group.id === openId}
                title={groupName(group)}
                sub={`${membersText(group, accountTotal)} · ${pluralize(grants(group), 'grant')}`}
                note={n > 0 ? `${n} waiting for approval` : undefined}
                trailing={
                  owner && origin === OWNED_TERM ? (
                    <TooltipProvider>
                      <Tooltip tooltip={owner} placement="top">
                        <Badge color="gray-inverse">{origin}</Badge>
                      </Tooltip>
                    </TooltipProvider>
                  ) : origin ? (
                    <Badge color="gray-inverse">{origin}</Badge>
                  ) : undefined
                }
              />
            )
          })
        )}
      </div>
    </div>
  )
}
