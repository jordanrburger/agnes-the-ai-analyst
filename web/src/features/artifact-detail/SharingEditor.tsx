import {
  Button,
  Combobox,
  FormGroup,
  Label,
  RadioGroup,
  SearchInput,
  Select,
  TextInput,
} from '@keboola/design'
import { Globe, Lock, Search, User, Users } from '@keboola/design/icons'
import { useId, useState } from 'react'
import { ListRow, Note, StateView } from '../../patterns'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import type { PersonMatch, ShareTarget } from './api'
import type { UseArtifactSharing } from './useArtifactSharing'
import { useChoiceOrientation } from './useChoiceOrientation'
import { SharingSummary } from './SharingSummary'
import { AccessEndField, endedAccess } from './AccessEndField'
import { FOREIGN_END_REASON } from './sharing'

const ROLES = [
  { value: 'read', label: 'Reader', hint: 'Opens and reads the artifact' },
  { value: 'contribute', label: 'Commenter', hint: 'Reads and adds comments' },
  {
    value: 'manage',
    label: 'Editor',
    hint: 'Publishes versions and changes settings. Cannot change sharing.',
  },
]

type Target =
  | { key: string; label: string; person: PersonMatch; group?: never }
  | { key: string; label: string; group: ShareTarget; person?: never }

export function SharingEditor({
  sharing,
  ownerLabel,
  brand = 'this instance',
  summaryInEditor = false,
}: {
  sharing: UseArtifactSharing
  ownerLabel?: string
  brand?: string
  summaryInEditor?: boolean
}) {
  const passwordId = useId()
  const orientation = useChoiceOrientation()
  const [pickerKey, setPickerKey] = useState(0)
  const [recipientQuery, setRecipientQuery] = useState('')
  const draft = sharing.draft
  if (sharing.loading && !draft) return <StateView state="loading" message="Loading sharing…" />
  if (!draft && !sharing.canShare)
    return <StateView state="blocked" message="You cannot change sharing for this artifact." />
  if (!draft)
    return (
      <StateView
        state="failed"
        message={sharing.error || 'Sharing could not be loaded.'}
        action={
          <Button variant="secondary" onClick={() => void sharing.retry()}>
            Try again
          </Button>
        }
      />
    )
  const disabled = sharing.busy || !sharing.canShare
  const endDisabledReason = sharing.canShare
    ? 'Wait until saving finishes.'
    : 'You cannot change who can open this artifact.'
  const grantEnds = (grant: (typeof draft.grants)[number]) =>
    grant.isEveryone ? draft.everyoneEndsAt : grant.endsAt
  const targets: Target[] = [
    ...sharing.groups
      .filter(
        (group) =>
          !group.is_everyone &&
          !draft.grants.some(
            (grant) => grant.kind === 'group' && grant.id === group.id && !grant.removed,
          ) &&
          matchesAllTerms([group.name], sharing.query),
      )
      .map((group) => ({ key: `group:${group.id}`, label: group.name, group })),
    ...sharing.people
      .filter(
        (person) =>
          !draft.grants.some(
            (grant) =>
              grant.kind === 'person' &&
              grant.email?.toLowerCase() === person.email.toLowerCase() &&
              !grant.removed,
          ),
      )
      .map((person) => ({
        key: `person:${person.user_id}`,
        label: person.name || person.email,
        person,
      })),
  ]
  const grants = draft.grants.filter((grant) =>
    matchesAllTerms([grant.name, grant.email || ''], recipientQuery),
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-6 tw:text-sm">
      {summaryInEditor && <SharingSummary sharing={sharing} />}
      {!sharing.canShare && (
        <p className="tw:m-0 tw:text-muted-foreground">
          You cannot change sharing for this artifact.
        </p>
      )}
      <div className="tw:flex tw:flex-col tw:gap-2">
        <p className="tw:m-0 tw:font-semibold">Who can open it</p>
        <RadioGroup
          value={draft.audience}
          onValueChange={sharing.setAudience}
          variant="radio-block"
          orientation={orientation}
          disabled={disabled}
          aria-label="Who can open it"
        >
          <RadioGroup.Item
            value="private"
            description="You and the people and groups listed below."
          >
            <Lock size={16} aria-hidden /> Only selected people
          </RadioGroup.Item>
          <RadioGroup.Item value="everyone" description={`Everyone signed in to ${brand}.`}>
            <Users size={16} aria-hidden /> Everyone
          </RadioGroup.Item>
          <RadioGroup.Item
            value="public"
            disabled={!sharing.publicLinks}
            description={
              sharing.publicLinks
                ? 'Anyone with the link, without signing in.'
                : 'Public links are turned off on this instance.'
            }
          >
            <Globe size={16} aria-hidden /> Public link
          </RadioGroup.Item>
        </RadioGroup>
      </div>
      {draft.audience === 'everyone' && (
        <AccessEndField
          target="Everyone"
          endsAt={draft.everyoneEndsAt}
          disabled={disabled}
          disabledReason={endDisabledReason}
          problem={sharing.endProblems.everyone}
          onChange={(endsAt) => sharing.setEnds('everyone', endsAt)}
        />
      )}
      {draft.audience === 'public' && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <AccessEndField
            target="the public link"
            endsAt={draft.publicEndsAt}
            disabled={disabled}
            disabledReason={endDisabledReason}
            problem={sharing.endProblems.public}
            onChange={(endsAt) => sharing.setEnds('public', endsAt)}
          />
          <Select
            aria-label="Public link password"
            disabled={disabled}
            value={draft.passwordMode}
            onValueChange={(value) => {
              if (value === 'keep' || value === 'set' || value === 'remove')
                sharing.setPasswordMode(value)
            }}
            items={[
              {
                value: 'keep',
                label: draft.hasPassword ? 'Keep existing password' : 'No password',
              },
              { value: 'set', label: draft.hasPassword ? 'Change password' : 'Require a password' },
              ...(draft.hasPassword ? [{ value: 'remove', label: 'Remove password' }] : []),
            ]}
          />
          {draft.passwordMode === 'set' && (
            <FormGroup>
              <Label htmlFor={passwordId}>Password</Label>
              <TextInput
                id={passwordId}
                type="password"
                autoComplete="new-password"
                value={draft.password}
                disabled={disabled}
                onValueChange={sharing.setPassword}
              />
            </FormGroup>
          )}
        </div>
      )}
      <div className="tw:flex tw:flex-col tw:gap-2">
        <p className="tw:m-0 tw:font-semibold">People and groups</p>
        {sharing.canShare && (
          <Combobox<Target>
            key={pickerKey}
            aria-label="Add people or groups"
            placeholder="Search people or groups"
            prefix={<Search size={16} aria-hidden />}
            items={targets}
            value={null}
            allowClear={false}
            filter={null}
            disabled={disabled}
            isLoading={sharing.searchLoading}
            itemToStringLabel={(target) => target.label}
            itemToIcon={(target) =>
              target.group ? <Users size={16} aria-hidden /> : <User size={16} aria-hidden />
            }
            itemToLabel={(target) => (
              <span>
                {target.label} · {target.group ? 'Group' : target.person.email}
              </span>
            )}
            isItemEqualToValue={(a, b) => a.key === b.key}
            onQueryChange={sharing.setQuery}
            empty={
              sharing.query.trim().length < 2
                ? 'Type at least two characters to find people.'
                : 'No matching people or groups.'
            }
            onValueChange={(target) => {
              if (!target) return
              if (target.group) sharing.addGroup(target.group)
              else sharing.addPerson(target.person)
              sharing.setQuery('')
              setPickerKey((key) => key + 1)
            }}
          />
        )}
        {sharing.searchError && (
          <p role="alert" className="tw:m-0">
            {sharing.searchError} Try searching again.
          </p>
        )}
        {sharing.canShare && (
          <p className="tw:m-0 tw:text-muted-foreground">
            Adding someone keeps the audience and everyone already listed.
          </p>
        )}
        <ListRow
          interactive={false}
          title={ownerLabel || sharing.ownerLabel}
          meta="Owner"
          mark={<User size={16} aria-hidden />}
        />
        {draft.grants.length > QUICK_FILTER_THRESHOLD && (
          <SearchInput
            aria-label="Find a person or group with access"
            placeholder="Find a person or group with access"
            value={recipientQuery}
            onValueChange={setRecipientQuery}
          />
        )}
        {grants.map((grant) => (
          <ListRow
            key={grant.key}
            interactive={false}
            title={grant.name}
            mark={
              grant.kind === 'group' ? (
                <Users size={16} aria-hidden />
              ) : (
                <User size={16} aria-hidden />
              )
            }
            sub={grant.kind === 'group' ? 'Group' : grant.email}
            muted={grant.removed || endedAccess(grantEnds(grant))}
            note={
              grant.removed
                ? draft.audience !== 'private'
                  ? 'Role will be removed after saving. The broader audience still gives access.'
                  : 'Role will be removed after saving. Access through another group may remain.'
                : grant.foreign
                  ? 'Shared by an administrator or a previous owner. You can lower this role, end its access earlier or remove it.'
                  : grant.locked && grant.kind === 'person'
                    ? 'An access end date cannot be set: this account cannot be resolved.'
                    : undefined
            }
            action={
              grant.removed ? (
                <Button
                  variant="secondary"
                  size="small"
                  disabled={sharing.busy}
                  disabledReason={
                    sharing.canShare ? undefined : 'You cannot change who can open this artifact.'
                  }
                  onClick={() => sharing.undo(grant.key)}
                >
                  Undo
                </Button>
              ) : (
                <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
                  {!grant.locked && (!grant.isEveryone || draft.audience !== 'everyone') && (
                    <AccessEndField
                      target={grant.name}
                      endsAt={grantEnds(grant)}
                      disabled={disabled}
                      disabledReason={endDisabledReason}
                      problem={sharing.endProblems[grant.isEveryone ? 'everyone' : grant.key]}
                      latest={sharing.endLimit(grant)}
                      latestReason={FOREIGN_END_REASON}
                      onChange={(endsAt) =>
                        sharing.setEnds(grant.isEveryone ? 'everyone' : grant.key, endsAt)
                      }
                    />
                  )}
                  <Select
                    aria-label={`Role for ${grant.name}`}
                    items={[
                      ...ROLES.filter((role) =>
                        sharing.allowedRoles(grant).some((level) => level === role.value),
                      ),
                      ...(!grant.locked
                        ? [
                            {
                              value: 'remove',
                              label: 'Remove this role',
                              hint: 'Other sources of access may remain',
                            },
                          ]
                        : []),
                    ]}
                    value={grant.level}
                    disabled={disabled || grant.locked}
                    onValueChange={(value) => {
                      if (value === 'read' || value === 'contribute' || value === 'manage')
                        sharing.changeRole(grant.key, value)
                      else if (value === 'remove') sharing.remove(grant.key)
                    }}
                  />
                </div>
              )
            }
          />
        ))}
        {grants.length === 0 && (
          <StateView
            state={recipientQuery ? 'nothing_found' : 'empty'}
            message={
              recipientQuery
                ? 'No people or groups match this search.'
                : sharing.canShare
                  ? 'No named people or groups. Add someone above to give them a role.'
                  : 'No named people or groups have been given a role.'
            }
            action={
              recipientQuery ? (
                <Button variant="invisible" onClick={() => setRecipientQuery('')}>
                  Clear search
                </Button>
              ) : undefined
            }
          />
        )}
      </div>
      {sharing.error && (
        <Note
          tone="danger"
          role="alert"
          actions={[{ label: 'Try again', onClick: () => void sharing.retry() }]}
        >
          {sharing.error}
        </Note>
      )}
      {sharing.dirty && (
        <p role="status" className="tw:m-0">
          <strong>After saving:</strong> {sharing.proposedSummary}
        </p>
      )}
      {sharing.feedback && (
        <p role="status" className="tw:m-0">
          {sharing.feedback}
        </p>
      )}
      {sharing.canShare && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button
            variant="primary"
            disabled={sharing.busy}
            disabledReason={sharing.dirty ? undefined : 'Nothing to save yet.'}
            onClick={() => void sharing.save()}
          >
            {sharing.busy ? 'Saving…' : 'Save sharing'}
          </Button>
          <Button
            variant="invisible"
            disabled={sharing.busy}
            disabledReason={sharing.dirty ? undefined : 'Nothing to cancel.'}
            onClick={sharing.cancel}
          >
            Cancel
          </Button>
        </div>
      )}
    </div>
  )
}
