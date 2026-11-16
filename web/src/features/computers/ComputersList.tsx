import { Badge, Button } from '@keboola/design'
import type { MouseEvent } from 'react'
import {
  ListRow,
  QUICK_FILTER_THRESHOLD,
  StateView,
  StatusMark,
  Timestamp,
  matchesAllTerms,
} from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { humanError } from '../../api/errorMessages'
import { computerStatus, isAsleep, type Computer } from './model'

export interface ComputersListProps {
  computers: Computer[] | undefined
  pending: boolean
  error: unknown
  failed: boolean
  onRetry: () => void
  selectedId: string | undefined
  term: string
  onTerm: (term: string) => void
  hrefFor: (id: string) => string
  onOpen: (id: string) => void
  onNew: () => void
  phone: boolean
}

function Sub({ computer }: { computer: Computer }) {
  return (
    <>
      {isAsleep(computer) ? 'Asleep · ' : null}
      {computer.last_used_at ? (
        <>
          Last used <Timestamp value={computer.last_used_at} />
        </>
      ) : (
        'Not used yet'
      )}
    </>
  )
}

export function ComputersList({
  computers,
  pending,
  error,
  failed,
  onRetry,
  selectedId,
  term,
  onTerm,
  hrefFor,
  onOpen,
  onNew,
  phone,
}: ComputersListProps) {
  const all = computers ?? []
  const filtering = all.length > QUICK_FILTER_THRESHOLD
  const rows = filtering ? all.filter((computer) => matchesAllTerms(computer.name, term)) : all
  return (
    <div className="split-view__list">
      <ListPaneHeader
        title="Your computers"
        phone={phone}
        search={
          filtering
            ? {
                label: 'Search computers',
                placeholder: 'Search by name…',
                value: term,
                onChange: onTerm,
              }
            : undefined
        }
      />
      <div className="split-view__rows">
        {pending ? (
          <StateView state="loading" message="Loading computers" />
        ) : failed ? (
          <StateView
            state="failed"
            message={`Could not load your computers. ${humanError(error)}`}
            action={<Button onClick={onRetry}>Try again</Button>}
          />
        ) : all.length === 0 ? (
          <StateView
            state="empty"
            message="You have no computer yet. Create one and your agents can work in it."
            action={
              <Button variant="primary" onClick={onNew}>
                New computer
              </Button>
            }
          />
        ) : rows.length === 0 ? (
          <StateView
            state="nothing_found"
            message={`No computer matches “${term}”.`}
            action={<Button onClick={() => onTerm('')}>Clear search</Button>}
          />
        ) : (
          rows.map((computer) => {
            const status = computerStatus(computer)
            return (
              <ListRow
                key={computer.id}
                href={hrefFor(computer.id)}
                onClick={(event: MouseEvent<HTMLAnchorElement>) => {
                  if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
                  event.preventDefault()
                  onOpen(computer.id)
                }}
                selected={computer.id === selectedId}
                title={
                  <>
                    {computer.name}
                    {computer.is_default ? (
                      <>
                        {' '}
                        <Badge variant="tag" color="gray-inverse">
                          Default
                        </Badge>
                      </>
                    ) : null}
                  </>
                }
                sub={<Sub computer={computer} />}
                trailing={<StatusMark quiet tone={status.tone} label={status.label} />}
              />
            )
          })
        )}
      </div>
    </div>
  )
}
