import { Button, Label, Select, TextInput } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction, LongList, matchesAllTerms, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { Channel, ChannelMember, ChannelRole, ChannelsClient } from './api'
import { channelErrorText } from './errors'

const ROLE_LABEL: Record<ChannelRole, string> = {
  owner: 'Owner',
  manager: 'Manager',
  member: 'Member',
}

const ROLE_ITEMS = (['member', 'manager', 'owner'] as ChannelRole[]).map((value) => ({
  value,
  label: ROLE_LABEL[value],
}))

export interface MembersSectionProps {
  channel: Channel
  members: ChannelMember[]
  client: ChannelsClient
  onChanged: () => Promise<unknown>
  onLeft: () => void
}

function personLabel(member: ChannelMember): string {
  return member.name || member.email || member.user_id
}

export function MembersSection({
  channel,
  members,
  client,
  onChanged,
  onLeft,
}: MembersSectionProps) {
  const viewerId = channel.viewer_user_id ?? ''
  const isOwner = channel.role === 'owner'
  const canManage = (isOwner || channel.role === 'manager') && channel.status !== 'archived'
  const archived = channel.status === 'archived'
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<ChannelRole>('member')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [removing, setRemoving] = useState<ChannelMember | null>(null)

  const run = async (action: () => Promise<unknown>, done: string): Promise<boolean> => {
    setBusy(true)
    setError(null)
    try {
      await action()
      await onChanged()
      toast.success(done)
      return true
    } catch (e) {
      setError(channelErrorText(e))
      return false
    } finally {
      setBusy(false)
    }
  }

  const add = async () => {
    const trimmed = email.trim()
    if (trimmed === '') {
      setError('Enter the email address of the person to add.')
      return
    }
    const added = await run(
      () => client.addMember(channel.id, { email: trimmed, role }),
      'Member added.',
    )
    if (added) {
      setEmail('')
      setRole('member')
    }
  }

  const confirmRemove = async () => {
    if (!removing) return
    const target = removing
    const leaving = target.user_id === viewerId
    const removed = await run(
      () => client.removeMember(channel.id, target.user_id),
      leaving ? 'You left the channel.' : 'Member removed.',
    )
    setRemoving(null)
    if (removed && leaving) onLeft()
  }

  const mayRemove = (member: ChannelMember): boolean => {
    if (archived) return false
    if (member.user_id === viewerId) return true
    if (!canManage) return false
    return member.role !== 'owner' || isOwner
  }

  const removeLabel = (member: ChannelMember) => (member.user_id === viewerId ? 'Leave' : 'Remove')
  const addableRoles = ROLE_ITEMS.filter((item) => item.value !== 'owner' || isOwner)

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <LongList
        rows={members}
        noun={{ one: 'member', other: 'members' }}
        searchFrom={5}
        matches={(row, term) => matchesAllTerms([row.name ?? '', row.email ?? ''], term)}
      >
        {(visible, state) =>
          state === 'nothing_found' ? (
            <StateView state="nothing_found" message="No member matches that search." />
          ) : (
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
              {visible.map((member) => (
                <li
                  key={member.user_id}
                  className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-3"
                >
                  <span className="tw:min-w-0">
                    <strong>{personLabel(member)}</strong>
                    {member.user_id === viewerId && ' (you)'}
                    {member.email && member.name && (
                      <span className="tw:block tw:text-sm tw:opacity-70">{member.email}</span>
                    )}
                  </span>
                  <span className="tw:flex tw:items-center tw:gap-2">
                    {isOwner && !archived ? (
                      <Select
                        aria-label={`Role of ${personLabel(member)}`}
                        items={ROLE_ITEMS}
                        value={member.role}
                        disabled={busy}
                        onValueChange={(value) => {
                          if (value === member.role) return
                          void run(
                            () => client.setRole(channel.id, member.user_id, value as ChannelRole),
                            'Role changed.',
                          )
                        }}
                      />
                    ) : (
                      <span>{ROLE_LABEL[member.role as ChannelRole] ?? member.role}</span>
                    )}
                    {mayRemove(member) && (
                      <Button
                        type="button"
                        variant="danger"
                        size="small"
                        disabled={busy}
                        onClick={() => setRemoving(member)}
                      >
                        {removeLabel(member)}
                      </Button>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          )
        }
      </LongList>
      {canManage && (
        <form
          className="tw:flex tw:flex-col tw:gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            void add()
          }}
        >
          <Label htmlFor="channel-add-email">Add a person by email</Label>
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <TextInput
              id="channel-add-email"
              className="tw:w-72"
              type="email"
              value={email}
              autoComplete="off"
              placeholder="name@example.com"
              onValueChange={setEmail}
            />
            <Select
              aria-label="Role of the new member"
              className="tw:w-40"
              items={addableRoles}
              value={role}
              onValueChange={(value) => setRole(value as ChannelRole)}
            />
            <Button type="submit" variant="primary" disabled={busy}>
              Add
            </Button>
          </div>
          <p className="tw:m-0 tw:text-sm tw:opacity-70">
            They must have chat access and be able to read all of this channel’s data.
          </p>
        </form>
      )}
      {error && (
        <div role="alert">
          <Note tone="danger">{error}</Note>
        </div>
      )}
      <ConfirmAction
        open={removing !== null}
        title={removing?.user_id === viewerId ? 'Leave this channel?' : 'Remove this member?'}
        body={
          removing?.user_id === viewerId
            ? 'You will no longer see this channel. Your past messages stay, with your name.'
            : `${removing ? personLabel(removing) : ''} will lose access at once. Their past messages stay, with their name.`
        }
        confirmLabel={removing?.user_id === viewerId ? 'Leave' : 'Remove'}
        busyLabel="Working…"
        busy={busy}
        tone="danger"
        onCancel={() => setRemoving(null)}
        onConfirm={() => void confirmRemove()}
      />
    </div>
  )
}
