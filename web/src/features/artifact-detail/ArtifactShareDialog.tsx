import { Button, Combobox, Select } from '@keboola/design'
import { Globe, Lock, Search, User, Users } from '@keboola/design/icons'
import { useEffect, useState } from 'react'
import { DialogShell, ListRow, ListSearch, Note, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { SHARING_LABEL } from '../../patterns/sharing'
import { copyText } from '../../patterns/useCopy'
import { copiedLinkMessage } from '../share-dialog/copiedLink'
import type { ApiClient } from '../../api/client'
import type { AccessRequestItem, ArtifactDetail, ArtifactDetailApi, PageContext } from './api'
import type { Reach } from './access'
import { AccessRequestsSection } from './AccessRequestsSection'
import { GuestsSection } from './GuestsSection'
import {
  AfterSaving,
  AllowDataNote,
  BlockedNote,
  CheckFailedNote,
  LeftOutNote,
  OutcomeText,
} from '../share-dialog/OutcomeNotes'
import { AccessRow } from './AccessRow'
import { DataDecisions, RevokeDataButton } from './DataDecisions'
import { SHARING_ROLES, shareTargets, type ShareTargetOption } from './shareTargets'
import { useArtifactSharing } from './useArtifactSharing'

export interface ArtifactShareDialogProps {
  open: boolean
  api: ApiClient
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  context: PageContext
  brand: string
  requests: AccessRequestItem[]
  guests?: boolean
  onClose: () => void
  onMoreOptions: () => void
}

function audienceItems(brand: string, publicLinks: boolean) {
  return [
    {
      value: 'private',
      label: SHARING_LABEL.private,
      hint: 'Only the people and groups above can open it.',
    },
    {
      value: 'everyone',
      label: SHARING_LABEL.everyone,
      hint: `Everyone signed in to ${brand} can open it.`,
    },
    ...(publicLinks
      ? [
          {
            value: 'public',
            label: SHARING_LABEL.public,
            hint: 'Anyone who has the link can open it, without signing in.',
          },
        ]
      : []),
  ]
}

function AudienceIcon({ audience }: { audience: Reach }) {
  if (audience === 'public') return <Globe size={20} aria-hidden />
  if (audience === 'everyone') return <Users size={20} aria-hidden />
  return <Lock size={20} aria-hidden />
}

export function ArtifactShareDialog({
  open,
  api,
  client,
  artifact,
  context,
  brand,
  requests,
  guests = false,
  onClose,
  onMoreOptions,
}: ArtifactShareDialogProps) {
  const sharing = useArtifactSharing({ client, artifact, context, brand, enabled: open })
  const [pickerKey, setPickerKey] = useState(0)
  const [leaving, setLeaving] = useState(false)
  const [recipientQuery, setRecipientQuery] = useState('')
  const [guestDraft, setGuestDraft] = useState(false)
  useEffect(() => {
    if (open) {
      setLeaving(false)
      setRecipientQuery('')
    }
  }, [open])
  const draft = sharing.draft
  const grants = (draft?.grants ?? []).filter((grant) =>
    matchesAllTerms([grant.name, grant.email || ''], recipientQuery),
  )
  const title = `Share “${artifact.title || 'Untitled'}”`
  const disabled = sharing.busy || !sharing.canShare
  const link = sharing.savedUrl
  const audiences = audienceItems(brand, sharing.publicLinks || draft?.audience === 'public')
  const audienceHint = audiences.find((item) => item.value === draft?.audience)?.hint
  const close = () => {
    if (sharing.busy || sharing.allowing || sharing.revoking) return
    sharing.cancel()
    onClose()
  }
  const body = !draft ? (
    sharing.loading ? (
      <StateView state="loading" message="Loading sharing" />
    ) : (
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
  ) : (
    <div className="tw:flex tw:flex-col tw:gap-6 tw:text-sm">
      {requests.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p className="tw:m-0 tw:font-semibold">
            {pluralize(requests.length, 'person asks', 'people ask')} for access
          </p>
          <AccessRequestsSection
            client={client}
            artifactId={artifact.id}
            requests={requests}
            quickShare
          />
        </div>
      )}
      <>
        <LeftOutNote people={sharing.leftOut} onDismiss={sharing.dismissLeftOut} />
        <BlockedNote check={sharing.check} linkPending={sharing.linkPending} linkFirst />
        <CheckFailedNote check={sharing.check} />
        <AllowDataNote
          count={sharing.waitingCount}
          saveFirst={sharing.linkUnsaved}
          onAllow={sharing.startAllowing}
        />
      </>
      <Combobox<ShareTargetOption>
        key={pickerKey}
        aria-label="Add people and groups"
        placeholder="Add people and groups"
        prefix={<Search size={16} aria-hidden />}
        items={shareTargets(draft, sharing.groups, sharing.people, sharing.query)}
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
          setPickerKey((value) => value + 1)
        }}
      />
      {sharing.searchError && (
        <Note tone="danger" role="alert">
          {sharing.searchError} Try searching again.
        </Note>
      )}
      <div className="tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0 tw:font-semibold">People with access</p>
        <ListRow
          interactive={false}
          title={context.owner_label || sharing.ownerLabel}
          mark={<User size={16} aria-hidden />}
          meta="Owner"
        />
        {(draft.grants.length > QUICK_FILTER_THRESHOLD || recipientQuery.trim() !== '') && (
          <ListSearch
            count={draft.grants.length}
            noun={{ one: 'person or group', other: 'people and groups' }}
            value={recipientQuery}
            onChange={setRecipientQuery}
          />
        )}
        {grants.length === 0 && recipientQuery && (
          <StateView
            state="nothing_found"
            message="No people or groups match this search."
            action={
              <Button variant="invisible" onClick={() => setRecipientQuery('')}>
                Clear search
              </Button>
            }
          />
        )}
        {grants.map((grant) => {
          const line = sharing.outcomeLineOf(grant)
          return (
            <AccessRow
              key={grant.key}
              title={grant.name}
              sub={grant.kind === 'group' ? 'Group' : grant.email}
              muted={grant.removed}
              mark={
                grant.kind === 'group' ? (
                  <Users size={16} aria-hidden />
                ) : (
                  <User size={16} aria-hidden />
                )
              }
              note={
                grant.removed ? (
                  'Loses this role when you save.'
                ) : line ? (
                  <OutcomeText line={line} />
                ) : undefined
              }
              actions={
                grant.removed ? (
                  <Button
                    variant="secondary"
                    size="small"
                    disabled={sharing.busy}
                    disabledReason={sharing.busy ? 'Wait until saving finishes.' : undefined}
                    onClick={() => sharing.undo(grant.key)}
                  >
                    Undo
                  </Button>
                ) : (
                  <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-end tw:gap-2">
                    <RevokeDataButton sharing={sharing} grant={grant} />
                    <div className="tw:w-36">
                      <Select
                        aria-label={`Role for ${grant.name}`}
                        items={[
                          ...SHARING_ROLES.filter((role) =>
                            sharing.allowedRoles(grant).some((level) => level === role.value),
                          ),
                          ...(!grant.locked
                            ? [
                                {
                                  value: 'remove',
                                  label: 'Remove access',
                                  hint: 'Other access may remain',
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
                  </div>
                )
              }
            />
          )
        })}
      </div>
      <div className="tw:flex tw:flex-col tw:gap-2">
        <p className="tw:m-0 tw:font-semibold">General access</p>
        <ListRow
          interactive={false}
          mark={<AudienceIcon audience={draft.audience} />}
          title={
            <div className="tw:w-56">
              <Select
                aria-label="Who can open the link"
                items={audiences}
                value={draft.audience}
                disabled={disabled}
                onValueChange={(value) => {
                  if (value === 'private' || value === 'everyone' || value === 'public')
                    sharing.setAudience(value)
                }}
              />
            </div>
          }
          sub={audienceHint}
        />
        {draft.audience === 'public' && draft.passwordMode === 'keep' && (
          <p className="tw:m-0 tw:text-muted-foreground">
            {draft.hasPassword ? 'The link asks for a password. ' : ''}A password and access end
            dates are under More options.
          </p>
        )}
      </div>
      {guests && (
        <GuestsSection client={client} artifactId={artifact.id} onDirtyChange={setGuestDraft} />
      )}
      {sharing.dirty && <AfterSaving text={sharing.afterSaving} />}
      {sharing.feedback && (
        <p role="status" className="tw:m-0">
          {sharing.feedback}
        </p>
      )}
    </div>
  )
  return (
    <>
      <DialogShell
        open={open}
        title={title}
        size="large"
        dirty={sharing.dirty || guestDraft}
        error={draft ? (sharing.error ?? undefined) : undefined}
        onDismiss={close}
        handOff={leaving ? onMoreOptions : null}
        body={body}
        actions={
          <>
            <Button
              variant="secondary"
              disabled={!link}
              disabledReason={link ? undefined : 'This artifact has no published version yet.'}
              onClick={() =>
                void copyText(link, {
                  copied: copiedLinkMessage(sharing.savedSummary, sharing.dirty || guestDraft),
                })
              }
            >
              Copy link
            </Button>
            <Button
              variant="invisible"
              disabled={sharing.busy || sharing.dirty}
              disabledReason={
                sharing.busy
                  ? 'Wait until saving finishes.'
                  : sharing.dirty
                    ? 'Save or undo your changes first.'
                    : undefined
              }
              onClick={() => {
                setLeaving(true)
                close()
              }}
            >
              More options
            </Button>
            {sharing.dirty ? (
              <Button
                disabled={sharing.busy}
                disabledReason={sharing.refusal}
                onClick={() => void sharing.save()}
              >
                {sharing.busy ? 'Saving…' : 'Save'}
              </Button>
            ) : (
              <Button onClick={close}>Done</Button>
            )}
          </>
        }
      />
      <DataDecisions api={api} sharing={sharing} />
    </>
  )
}
