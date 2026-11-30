import { useId, useState, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Button, Label } from '@keboola/design'
import {
  ConfirmAction,
  ListRow,
  LongList,
  PersonPicker,
  QUICK_FILTER_THRESHOLD,
  StateView,
  Timestamp,
  matchesAllTerms,
  type PersonOption,
} from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import { toast } from '../../patterns/toast'
import type { issuesApi } from './api'
import type {
  IssueDetail,
  IssueParticipant,
  IssueParticipantEvent,
  IssueParticipants,
} from './types'
import { humanError } from '../../api/errorMessages'

export interface IssueParticipantsPanelProps {
  reportId: string
  participants: IssueParticipants
  history?: IssueParticipantEvent[] | null
  search: (term: string) => Promise<PersonOption[]>
  onAdd: (email: string) => Promise<unknown>
  adding: boolean
  onRemove: (person: IssueParticipant) => Promise<unknown>
  removing: boolean
}

const EVENT_WORDS: Record<string, string> = {
  added: 'Added',
  removed: 'Removed',
  left: 'Left',
}

const SKIP_WORDS: Record<string, string> = {
  not_a_user: 'is on the support ticket but does not use this instance, so was not added',
  limit: 'is on the support ticket but the report has the most participants it takes',
}

function who(person: {
  name?: string | null
  email?: string | null
  user_id?: string | null
}): string {
  return person.user_id
    ? personLabel({ id: person.user_id, name: person.name, email: person.email })
    : person.name || person.email || 'Someone'
}

function byWhom(
  name: string | null | undefined,
  email: string | null | undefined,
  source?: string | null,
): string {
  return name || email || (source === 'support_tracker' ? 'support' : 'someone')
}

function historyLine(event: IssueParticipantEvent): string {
  if (event.event === 'skipped') {
    return who(event) + ' ' + (SKIP_WORDS[event.reason ?? ''] ?? 'was not added') + ' · '
  }
  if (event.event === 'not_on_ticket') {
    return who(event) + ' could not be added to the support ticket · '
  }
  const word = EVENT_WORDS[event.event] ?? event.event
  const actor =
    event.event === 'left' ? '' : ' by ' + byWhom(event.actor_name, event.actor_email, event.source)
  return word + ' ' + who(event) + actor + ' · '
}

export function IssueParticipantsPanel({
  reportId,
  participants,
  history,
  search,
  onAdd,
  adding,
  onRemove,
  removing,
}: IssueParticipantsPanelProps) {
  const pickerId = useId()
  const [removingPerson, setRemovingPerson] = useState<IssueParticipant | null>(null)
  const people = participants.people
  const full = people.length >= participants.max
  const onReport = new Set(people.map((person) => person.user_id))

  const confirmRemove = () => {
    if (!removingPerson) return
    onRemove(removingPerson).then(
      () => setRemovingPerson(null),
      () => setRemovingPerson(null),
    )
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:text-sm tw:font-semibold">
        Participants{people.length > 0 ? ' (' + people.length + ')' : ''}
      </h3>
      <p className="tw:text-sm tw:text-muted-foreground">
        {people.length === 0
          ? 'Only the reporter so far. '
          : 'Participants see this report as the reporter does. '}
        They can reply on it and get its updates.
      </p>
      {people.length > 0 && (
        <LongList
          rows={people}
          noun={{ one: 'participant', other: 'participants' }}
          searchFrom={QUICK_FILTER_THRESHOLD}
          matches={(person, term) => matchesAllTerms([person.name ?? '', person.email ?? ''], term)}
        >
          {(visible, state) =>
            state === 'nothing_found' ? (
              <StateView state="empty" message="Nobody matches." />
            ) : (
              <div>
                {visible.map((person) => (
                  <ListRow
                    key={person.user_id}
                    interactive={false}
                    title={who(person) + (person.you ? ' (you)' : '')}
                    sub={
                      <>
                        {(person.email && person.name ? person.email + ' · ' : '') +
                          'Added by ' +
                          byWhom(person.added_by_name, person.added_by_email, person.source) +
                          ' '}
                        <Timestamp value={person.added_at} />
                      </>
                    }
                    action={
                      person.you || participants.can_remove ? (
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={removing}
                          onClick={() => setRemovingPerson(person)}
                        >
                          {person.you ? 'Leave' : 'Remove'}
                        </Button>
                      ) : undefined
                    }
                  />
                ))}
              </div>
            )
          }
        </LongList>
      )}
      {participants.can_invite && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor={pickerId}>Add a participant</Label>
          <PersonPicker
            id={pickerId}
            source={'issue-participants:' + reportId}
            search={search}
            disabled={full || adding}
            taken={(person) => (onReport.has(person.id) ? 'Already on this report' : null)}
            invite={{
              domains: [],
              label: (email) => 'Add ' + email,
              onInvite: (email) => void onAdd(email).catch(() => undefined),
            }}
            onChange={(person) => {
              if (person) void onAdd(person.email).catch(() => undefined)
            }}
            nobodyMatches="Nobody matches. Type their full email address to add them."
          />
          <span className="tw:text-xs tw:text-muted-foreground">
            {full
              ? 'This report has ' + participants.max + ' participants, the most it takes.'
              : 'Someone who uses this instance. ' +
                people.length +
                ' of ' +
                participants.max +
                ' added.'}
          </span>
        </div>
      )}
      {history && history.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <h4 className="tw:text-xs tw:font-semibold">Who was added and removed</h4>
          <ul className="tw:flex tw:flex-col tw:gap-1 tw:text-xs tw:text-muted-foreground">
            {history.map((event, index) => (
              <li key={index}>
                {historyLine(event)}
                <Timestamp value={event.at} />
              </li>
            ))}
          </ul>
        </div>
      )}
      {removingPerson && (
        <ConfirmAction
          open
          title={removingPerson.you ? 'Leave this report?' : 'Remove ' + who(removingPerson) + '?'}
          body={
            removingPerson.you
              ? 'You stop seeing it and getting its updates. Someone on it can add you again.'
              : 'They stop seeing this report and getting its updates.'
          }
          confirmLabel={removingPerson.you ? 'Leave' : 'Remove'}
          busyLabel={removingPerson.you ? 'Leaving…' : 'Removing…'}
          busy={removing}
          onCancel={() => setRemovingPerson(null)}
          onConfirm={confirmRemove}
        />
      )}
    </section>
  )
}

export function useIssueParticipantsPanel(
  client: ReturnType<typeof issuesApi>,
  detail: IssueDetail | undefined,
  refresh: () => Promise<unknown>,
  onLeft: () => void,
): ReactNode {
  const add = useMutation({
    mutationFn: (email: string) => client.addParticipant(detail!.id, email),
    onSuccess: (done, email) => {
      toast(
        done.added
          ? 'Added ' + email + ' to #' + detail!.number + '.'
          : email + ' already takes part in #' + detail!.number + '.',
        'success',
      )
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })
  const remove = useMutation({
    mutationFn: (person: IssueParticipant) =>
      client.removeParticipant(detail!.id, person.you ? 'me' : person.user_id),
    onSuccess: (_done, person) => {
      toast(
        person.you
          ? 'You left #' + detail!.number + '.'
          : 'Removed ' + (person.name || person.email || 'them') + ' from #' + detail!.number + '.',
        'success',
      )
      if (person.you) onLeft()
      return refresh()
    },
    onError: (e: Error) => toast(humanError(e), 'error'),
  })
  if (!detail?.participants) return null
  return (
    <IssueParticipantsPanel
      reportId={detail.id}
      participants={detail.participants}
      history={detail.participant_history}
      search={(term) => client.people(detail.id, term)}
      onAdd={(email) => add.mutateAsync(email)}
      adding={add.isPending}
      onRemove={(person) => remove.mutateAsync(person)}
      removing={remove.isPending}
    />
  )
}
