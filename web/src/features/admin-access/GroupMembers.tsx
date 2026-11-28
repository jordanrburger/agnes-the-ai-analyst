import { Badge } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import {
  ConfirmAction,
  IndexBody,
  ListSearch,
  Note,
  PersonPicker,
  ResourceName,
  StateView,
  matchesAllTerms,
  type Column,
  type PersonOption,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { rawDetail } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { outsideDomainRefusal } from '../admin-users/refusals'
import { MEMBERS_KEY, type AccessApi, type GroupMember } from './api'
import { canEditMembers, isAdminGroup, memberSource, syncLabel, type AccessGroup } from './groups'
import { groupName } from './model'
import { isUnitGroup, unitFollowText } from './unitGroups'

export interface GroupMembersProps {
  group: AccessGroup
  client: AccessApi
  accountTotal: number
  refresh: () => Promise<unknown>
  confirmable: (call: (confirmOwned: boolean) => Promise<unknown>) => Promise<boolean>
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export function GroupMembers({
  group,
  client,
  accountTotal,
  refresh,
  confirmable,
}: GroupMembersProps) {
  const queryClient = useQueryClient()
  const key = [...MEMBERS_KEY, group.id]
  const members = useQuery({
    queryKey: key,
    queryFn: () => client.members(group.id),
    enabled: !group.is_everyone,
  })
  const { term, setTerm } = useUrlSearchTerm('members_q', {
    pin: { open: group.id },
    count: members.isSuccess ? members.data.length : undefined,
  })
  const [adding, setAdding] = useState<{ email: string; invite: boolean } | null>(null)
  const [removing, setRemoving] = useState<GroupMember | null>(null)
  const [outside, setOutside] = useState<{ email: string; message: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const name = groupName(group)
  const editable = canEditMembers(group)
  const search = useCallback((q: string) => client.people(q), [client])

  if (group.is_everyone)
    return (
      <Note tone="neutral">
        Membership is automatic: every account on this instance ({accountTotal}) is in Everyone, so
        there is nothing to add or remove.
      </Note>
    )

  const reload = async () => {
    await queryClient.invalidateQueries({ queryKey: MEMBERS_KEY })
    await refresh()
  }

  const add = async (email: string) => {
    setBusy(true)
    try {
      const done = await confirmable((confirm) => client.addMember(group.id, email, confirm))
      if (!done) return
      await reload()
      toast.success(`${email} added to ${name}`)
    } catch (error) {
      toast.error(`Could not add ${email}: ${errorText(error)}`)
    } finally {
      setBusy(false)
      setAdding(null)
    }
  }

  const invite = async (email: string, confirmOutside = false) => {
    setBusy(true)
    try {
      const response = await client.invite(email, confirmOutside)
      const refusal = confirmOutside ? null : outsideDomainRefusal(response.error)
      if (refusal) {
        setOutside({ email, message: refusal })
        return
      }
      if (rawDetail(response.error) === 'link_needs_super_admin')
        throw new Error(
          'email is not configured on this server, so only a super admin can invite someone',
        )
      if (!response.response.ok && response.response.status !== 409)
        throw new Error(`the account could not be created (${response.response.status})`)
      try {
        const done = await confirmable((confirm) => client.addMember(group.id, email, confirm))
        if (!done) {
          await reload()
          toast.error(
            `${email} has an account now, but was not added to ${name}. Add them again from the list.`,
          )
          return
        }
      } catch (error) {
        await reload()
        toast.error(
          `${email} has an account now, but could not be added to ${name}: ${errorText(error)}. Add them again from the list.`,
        )
        return
      }
      await reload()
      toast.success(
        response.response.status === 409
          ? `${email} already had an account and is now in ${name}`
          : response.data?.invite_email_sent
            ? `Invited ${email}: we emailed them a sign-in link and added them to ${name}`
            : `Created an account for ${email} and added it to ${name}. No email was sent; share the sign-in link from People.`,
      )
    } catch (error) {
      toast.error(`Could not invite ${email}: ${errorText(error)}`)
    } finally {
      setBusy(false)
      setAdding(null)
      if (confirmOutside) setOutside(null)
    }
  }

  const pick = (person: PersonOption | null) => {
    if (!person) return
    if (isAdminGroup(group)) setAdding({ email: person.email, invite: false })
    else void add(person.email)
  }

  const remove = async () => {
    if (!removing) return
    setBusy(true)
    try {
      const done = await confirmable((confirm) =>
        client.removeMember(group.id, removing.user_id, confirm),
      )
      if (!done) return
      await reload()
      toast.success(
        `${removing.name || removing.email} removed: they lose everything granted through ${name}`,
      )
      setRemoving(null)
    } catch (error) {
      toast.error(`Could not remove ${removing.name || removing.email}: ${errorText(error)}`)
    } finally {
      setBusy(false)
    }
  }

  const rows = members.data ?? []
  const memberIds = new Set(rows.map((m) => m.user_id))
  const shown = term.trim()
    ? rows.filter((m) => matchesAllTerms(`${m.name ?? ''} ${m.email}`, term.trim()))
    : rows

  const columns: Column<GroupMember>[] = [
    {
      id: 'person',
      header: 'Person',
      col: { width: '60%' },
      cell: (m) => <ResourceName title={m.name || m.email} meta={m.name ? m.email : undefined} />,
    },
    {
      id: 'source',
      header: 'How they are in it',
      cell: (m) => <Badge color="gray-inverse">{memberSource(m)}</Badge>,
    },
  ]

  return (
    <>
      {editable ? (
        <PersonPicker
          id={`add-member-${group.id}`}
          aria-label={`Add someone to ${name}`}
          placeholder="Add people by name or email"
          source="active-users"
          search={search}
          disabled={busy}
          taken={(p) => (memberIds.has(p.id) ? 'Already a member' : null)}
          invite={{
            domains: [],
            label: (email) => `Invite ${email} and add to ${name}`,
            onInvite: (email) =>
              isAdminGroup(group) ? setAdding({ email, invite: true }) : void invite(email),
          }}
          nobodyMatches="No account matches. Type a full address to invite them."
          onChange={pick}
        />
      ) : isUnitGroup(group) ? (
        <Note tone="neutral">
          Members follow the directory: {unitFollowText(group)}. People join and leave as the
          directory changes, so there is nothing to add or remove by hand; what this group can use
          is still yours to set below.
        </Note>
      ) : group.super_admin_only ? (
        <Note tone="neutral">
          Only a super admin changes who is in {name}. What this group can use is still yours to set
          below.
        </Note>
      ) : (
        <Note tone="neutral">
          Read-only here: {syncLabel(group)?.toLowerCase() ?? 'managed elsewhere'}. Add or remove
          people in that directory; what this group can use is still yours to set below.
        </Note>
      )}
      {(rows.length > 6 || (term !== '' && rows.length > 0)) && (
        <ListSearch
          count={rows.length}
          noun={{ one: 'member', other: 'members' }}
          value={term}
          onChange={setTerm}
        />
      )}
      {members.isError ? (
        <StateView
          state="failed"
          message={`Could not load the members: ${errorText(members.error)}`}
        />
      ) : (
        <IndexBody<GroupMember>
          columns={columns}
          rows={shown}
          rowKey={(m) => m.user_id}
          tableExtraClassName="data-table--stack"
          state={
            members.isPending
              ? 'loading'
              : rows.length === 0
                ? 'empty'
                : shown.length === 0
                  ? 'nothing_found'
                  : 'ready'
          }
          messages={{
            loading: 'Loading members',
            empty: editable
              ? 'Nobody yet. Add people above.'
              : 'Nobody in the unit has an account yet.',
            nothingFound: 'Nobody matches your search.',
          }}
          onClear={() => setTerm('')}
          rowActions={{
            label: (m) => `Actions for ${m.name || m.email}`,
            menu: (m) =>
              editable && (m.source === 'admin' || (group.owner_id && m.source === 'owner'))
                ? [{ label: 'Remove from group', danger: true, onSelect: () => setRemoving(m) }]
                : [],
          }}
        />
      )}
      <ConfirmAction
        open={adding !== null}
        title={`Add ${adding?.email ?? ''} to ${name}?`}
        body={`${name} is not an ordinary group: its members reach all data and can use the admin actions on this instance, whatever is granted to it. Where super admin mode is on, changing admins, instance settings and system secrets stays with super admins, and reading other people's conversations or the audit log needs its own right. You can remove them again.`}
        confirmLabel={`Add to ${name}`}
        busyLabel="Adding…"
        tone="primary"
        busy={busy}
        onCancel={() => setAdding(null)}
        onConfirm={() => adding && void (adding.invite ? invite(adding.email) : add(adding.email))}
      />
      <ConfirmAction
        open={outside !== null}
        title="Invite someone outside your sign-in domains?"
        body={outside?.message}
        confirmLabel="Invite anyway"
        busyLabel="Inviting…"
        tone="primary"
        busy={busy}
        onCancel={() => setOutside(null)}
        onConfirm={() => outside && void invite(outside.email, true)}
      />
      <ConfirmAction
        open={removing !== null}
        title={removing ? `Remove ${removing.name || removing.email} from ${name}?` : ''}
        body="They lose everything granted through this group, unless another group also grants it."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={busy}
        onCancel={() => setRemoving(null)}
        onConfirm={() => void remove()}
      />
    </>
  )
}
