import { Checkbox } from '@keboola/design'
import { useState } from 'react'
import {
  ConfirmAction,
  LongList,
  matchesAllTerms,
  pluralize,
  QUICK_FILTER_THRESHOLD,
  StateView,
} from '../../patterns'
import { AccessEndField } from '../artifact-detail/AccessEndField'
import { joinNames } from '../share-dialog/model'

const MOST_PEOPLE = 50

export interface AllowTarget {
  people: { id: string; name: string; isNew: boolean }[]
  tables: { id: string; name: string }[]
  fingerprint: string
}

export interface DataApprovalWrite {
  approve_data: { user_id: string; ends_at: string | null }[]
  expected_tables: string
}

export function AllowData({
  target,
  busy,
  otherChanges,
  onClose,
  onAllow,
}: {
  target: AllowTarget
  busy: boolean
  otherChanges: boolean
  onClose: () => void
  onAllow: (write: DataApprovalWrite) => void
}) {
  const only = target.people.length === 1 ? target.people[0] : undefined
  const [endsAt, setEndsAt] = useState<string | null>(null)
  const [chosen, setChosen] = useState<readonly string[]>(only ? [only.id] : [])
  const picked = target.people.filter((p) => chosen.includes(p.id))
  const blocked =
    picked.length === 0
      ? 'Choose who to allow.'
      : picked.length > MOST_PEOPLE
        ? `At most ${MOST_PEOPLE} people can be allowed at once. Choose fewer, then repeat.`
        : undefined
  return (
    <ConfirmAction
      open
      title={only ? `Allow ${only.name} the live data?` : 'Allow the live data?'}
      body="The service account may not serve them, so as an admin you decide. It counts for this one artifact and in their own browser only: their agents, the CLI and other tools do not get the numbers."
      confirmLabel={picked.some((p) => p.isNew) ? 'Share and allow data' : 'Allow data'}
      busyLabel="Saving…"
      busy={busy}
      confirmDisabled={blocked !== undefined}
      confirmDisabledReason={blocked}
      tone="primary"
      onCancel={onClose}
      onConfirm={() =>
        onAllow({
          approve_data: picked.map((p) => ({ user_id: p.id, ends_at: endsAt })),
          expected_tables: target.fingerprint,
        })
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
        {!only && (
          <LongList
            rows={target.people}
            noun={{ one: 'person', other: 'people' }}
            searchFrom={QUICK_FILTER_THRESHOLD}
            matches={(person, term) => matchesAllTerms([person.name], term)}
          >
            {(visible, state) =>
              state === 'nothing_found' ? (
                <StateView state="nothing_found" message="No person matches." />
              ) : (
                visible.map((person) => (
                  <Checkbox
                    key={person.id}
                    checked={chosen.includes(person.id)}
                    disabled={busy}
                    onCheckedChange={(on) =>
                      setChosen((now) =>
                        on === true ? [...now, person.id] : now.filter((id) => id !== person.id),
                      )
                    }
                  >
                    {person.name}
                  </Checkbox>
                ))
              )
            }
          </LongList>
        )}
        <p className="tw:m-0">
          {target.tables.length === 0
            ? 'The live data reads no tables.'
            : `They can see everything the service account reads from ${pluralize(target.tables.length, 'table')}: ${joinNames(target.tables.map((t) => t.name))}. This includes any later change to these tables or views.`}
        </p>
        <p className="tw:m-0">
          The data approval lasts as long as the share and stops when the artifact reads another
          table, its service account or its owner changes.
        </p>
        <AccessEndField
          target={only ? `the data approval of ${only.name}` : 'these data approvals'}
          label="Data approval ends"
          endsAt={endsAt}
          onChange={setEndsAt}
        />
        {otherChanges && (
          <p className="tw:m-0">Your other changes in this dialog are saved at the same time.</p>
        )}
      </div>
    </ConfirmAction>
  )
}
