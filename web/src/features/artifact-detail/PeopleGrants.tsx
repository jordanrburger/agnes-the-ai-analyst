import { Badge, Button, Select } from '@keboola/design'
import { Calendar, XIcon } from '@keboola/design/icons'
import {
  IconButton,
  LongList,
  PersonAvatar,
  QUICK_FILTER_THRESHOLD,
  StateView,
  matchesAllTerms,
} from '../../patterns'
import { OutcomeText } from '../share-dialog/OutcomeNotes'
import type { OutcomeLine } from '../share-dialog/outcome'
import type { PeopleEditor, ShareOwnership } from '../share-dialog/ShareDialog'
import { ROLE_ITEMS } from './access'
import { AccessEndField, endedAccess } from './AccessEndField'

export interface PeopleRowsProps {
  editor: PeopleEditor
  dating: string | null
  onDating: (key: string | null) => void
  isNew: (personId: string) => boolean
  ownership?: ShareOwnership
  outcome?: (personId: string) => OutcomeLine | null
}

const key = (personId: string) => `person:${personId}`
const MAKE_OWNER = 'make-owner'

export function PeopleRows({
  editor,
  dating,
  onDating,
  isNew,
  ownership,
  outcome,
}: PeopleRowsProps) {
  if (editor.people.length === 0) return null
  return (
    <LongList
      rows={editor.people}
      noun={{ one: 'person', other: 'people' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(person, term) => matchesAllTerms([person.name, person.email], term)}
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="No person with access matches." />
        ) : (
          visible.map((person) => {
            const ended = endedAccess(person.endsAt)
            const showEnd = Boolean(person.endsAt) || dating === key(person.id)
            const line = outcome?.(person.id) ?? null
            const offered = ownership?.offeredTo === person.id
            const roleItems =
              ownership?.onMakeOwner && !offered
                ? [...ROLE_ITEMS, { value: MAKE_OWNER, label: 'Make owner…' }]
                : ROLE_ITEMS
            return (
              <div
                key={person.id}
                className="share-row tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1 tw:py-2.5"
              >
                <PersonAvatar
                  user={{ name: person.name, email: person.email }}
                  size={32}
                  aria-hidden
                />
                <span className="tw:flex tw:min-w-0 tw:grow tw:basis-40 tw:flex-col">
                  <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-2">
                    <span
                      className="tw:truncate tw:text-sm tw:font-semibold"
                      title={person.name}
                      style={ended ? { color: 'var(--ds-text-muted)' } : undefined}
                    >
                      {person.name}
                    </span>
                    {isNew(person.id) && (
                      <Badge variant="pill" color="blue-inverse">
                        New
                      </Badge>
                    )}
                  </span>
                  {person.email && person.name !== person.email && (
                    <span
                      className="tw:truncate tw:text-xs tw:text-muted-foreground"
                      title={person.email}
                    >
                      {person.email}
                    </span>
                  )}
                  {line && <OutcomeText line={line} />}
                  {offered && ownership && (
                    <span className="tw:flex tw:items-center tw:gap-1 tw:text-xs tw:text-muted-foreground">
                      Ownership offered
                      {ownership.onCancel && (
                        <>
                          {' · '}
                          <Button
                            type="button"
                            variant="invisible"
                            size="small"
                            disabled={ownership.cancelling}
                            aria-label={`Cancel the ownership offer to ${person.name}`}
                            onClick={ownership.onCancel}
                          >
                            {ownership.cancelling ? 'Cancelling…' : 'Cancel'}
                          </Button>
                        </>
                      )}
                    </span>
                  )}
                </span>
                {line?.action && (
                  <Button
                    type="button"
                    variant="invisible"
                    size="small"
                    aria-label={line.action.description}
                    onClick={line.action.onClick}
                  >
                    {line.action.label}
                  </Button>
                )}
                <span className="tw:ml-auto tw:flex tw:items-center tw:gap-1">
                  {!ended && !person.endsAt && (
                    <Button
                      type="button"
                      variant="invisible"
                      size="small"
                      aria-label={`Add an access end date for ${person.name}`}
                      aria-expanded={dating === key(person.id)}
                      onClick={() => onDating(dating === key(person.id) ? null : key(person.id))}
                    >
                      <Calendar aria-hidden size={14} />
                      Add end date
                    </Button>
                  )}
                  {!ended && (
                    <Select
                      aria-label={`Role for ${person.name}`}
                      items={roleItems}
                      value={person.level}
                      onValueChange={(level) => {
                        if (level === MAKE_OWNER) ownership?.onMakeOwner?.(person)
                        else if (level) editor.setLevel(person.id, level)
                      }}
                    />
                  )}
                  <span className="share-row__remove">
                    <IconButton
                      label={`Remove ${person.name}`}
                      variant="invisible"
                      size="icon-sm"
                      onClick={() => editor.remove(person.id)}
                    >
                      <XIcon aria-hidden size={16} />
                    </IconButton>
                  </span>
                </span>
                {showEnd && (
                  <div className="tw:shrink-0 tw:grow tw:basis-full" style={{ paddingLeft: 44 }}>
                    <AccessEndField
                      target={person.name}
                      endsAt={person.endsAt ?? null}
                      open={dating === key(person.id)}
                      onOpenChange={(open) => onDating(open ? key(person.id) : null)}
                      onChange={(endsAt) => editor.setEnds(person.id, endsAt)}
                    />
                  </div>
                )}
              </div>
            )
          })
        )
      }
    </LongList>
  )
}
