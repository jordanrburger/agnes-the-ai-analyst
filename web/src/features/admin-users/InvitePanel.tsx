import { Button, Checkbox, FormGroup, Label, SearchInput, TextInput } from '@keboola/design'
import { useState } from 'react'
import { LoadFailed, Note, PanelSteps, StateView, type FailedQuery } from '../../patterns'
import { foldAccents } from './format'
import type { AdminGroup } from './types'
import { pluralize } from '../../patterns/pluralize'

const SEARCH_THRESHOLD = 6
const EMAIL_SHAPE = /^[^@\s]+@[^@\s]+$/

export interface InviteForm {
  email: string
  name: string
  sendInvite: boolean
  groupIds: string[]
}

export interface InvitePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  groups: FailedQuery & { data: AdminGroup[] | undefined; isPending: boolean; isError: boolean }
  busy: boolean
  error: string | null
  onSubmit: (form: InviteForm) => void
  onCreateGroup: (name: string) => Promise<AdminGroup>
}

function isPickable(group: AdminGroup): boolean {
  return !group.is_google_managed && group.name !== 'Everyone'
}

function groupSub(group: AdminGroup): string {
  if (group.name === 'Admin') return 'everything on this instance, no grant required'
  return group.description || pluralize(group.member_count ?? 0, 'member', 'members')
}

function matches(group: AdminGroup, term: string): boolean {
  const haystack = foldAccents(
    `${group.display_name || group.name} ${group.name} ${group.description ?? ''}`,
  )
  return foldAccents(term)
    .split(/\s+/)
    .filter(Boolean)
    .every((word) => haystack.includes(word))
}

export function InvitePanel({
  open,
  onOpenChange,
  groups,
  busy,
  error,
  onSubmit,
  onCreateGroup,
}: InvitePanelProps) {
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [sendInvite, setSendInvite] = useState(true)
  const [picked, setPicked] = useState<string[]>([])
  const [search, setSearch] = useState('')
  const [added, setAdded] = useState<AdminGroup[]>([])
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [groupError, setGroupError] = useState<string | null>(null)
  const [groupNote, setGroupNote] = useState<string | null>(null)

  const reset = () => {
    setEmail('')
    setName('')
    setSendInvite(true)
    setPicked([])
    setSearch('')
    setAdded([])
    setCreating(false)
    setNewName('')
    setGroupError(null)
    setGroupNote(null)
  }

  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) reset()
  }

  const known = [
    ...(groups.data ?? []),
    ...added.filter((a) => !(groups.data ?? []).some((g) => g.id === a.id)),
  ]
  const pickable = known.filter(isPickable)
  const visible = search.trim() ? pickable.filter((g) => matches(g, search)) : pickable

  const createGroup = async () => {
    const trimmed = newName.trim()
    if (!trimmed) {
      setGroupError('A name is required — it is what every grant is written against.')
      return
    }
    try {
      const created = await onCreateGroup(trimmed)
      setAdded((current) => [...current, created])
      setPicked((current) => [...current, created.id])
      setGroupNote(
        `${created.name} created and ticked. It carries nothing yet — give it something to use in Access.`,
      )
      setGroupError(null)
      setCreating(false)
      setNewName('')
      setSearch('')
    } catch (e) {
      setGroupError(`Could not create the group: ${e instanceof Error ? e.message : String(e)}`)
    }
  }

  const submit = () =>
    onSubmit({
      email: email.trim(),
      name: name.trim() || email.trim().split('@')[0] || '',
      sendInvite,
      groupIds: picked,
    })

  const person = (
    <>
      <FormGroup>
        <Label htmlFor="invite-email">Email</Label>
        <TextInput
          id="invite-email"
          type="email"
          value={email}
          autoComplete="off"
          onValueChange={setEmail}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="invite-name">Name (optional)</Label>
        <TextInput
          id="invite-name"
          value={name}
          placeholder="Defaults to the part before the @"
          autoComplete="off"
          onValueChange={setName}
        />
      </FormGroup>
      <Checkbox checked={sendInvite} onCheckedChange={(on) => setSendInvite(on === true)}>
        Send an invitation link
      </Checkbox>
    </>
  )

  const groupStep = (
    <>
      <p>Pick the groups this person joins. Groups decide what data and tools reach them.</p>
      <Note tone="neutral">
        Everyone is automatic — every account belongs to it, so it is not listed.
      </Note>
      {pickable.length > SEARCH_THRESHOLD && (
        <SearchInput
          aria-label="Search groups"
          placeholder="Search groups…"
          value={search}
          onValueChange={setSearch}
        />
      )}
      {groups.isPending ? (
        <StateView state="loading" message="Loading groups…" />
      ) : groups.isError ? (
        <>
          <LoadFailed what="the groups" query={groups} />
          <Note tone="neutral">You can still invite this person and add groups on their page.</Note>
        </>
      ) : visible.length === 0 ? (
        <p>
          {search.trim()
            ? 'No group matches that search.'
            : known.length === 0
              ? 'No groups yet.'
              : 'Every group is managed by Google Workspace.'}
        </p>
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {visible.map((group) => (
            <li key={group.id}>
              <Checkbox
                aria-label={`Join ${group.display_name || group.name}`}
                checked={picked.includes(group.id)}
                description={groupSub(group)}
                onCheckedChange={(on) =>
                  setPicked((current) =>
                    on === true ? [...current, group.id] : current.filter((x) => x !== group.id),
                  )
                }
              >
                {group.display_name || group.name}
                {group.name !== 'Admin' &&
                  ` · ${pluralize(group.grant_count ?? 0, 'resource', 'resources')}`}
              </Checkbox>
            </li>
          ))}
        </ul>
      )}
      {groupNote && <Note tone="neutral">{groupNote}</Note>}
      {creating ? (
        <>
          <FormGroup>
            <Label htmlFor="invite-new-group">New group name</Label>
            <TextInput
              id="invite-new-group"
              value={newName}
              autoComplete="off"
              onValueChange={setNewName}
              onKeyDown={(event) => {
                if (event.key !== 'Enter') return
                event.preventDefault()
                void createGroup()
              }}
            />
          </FormGroup>
          {groupError && <Note tone="danger">{groupError}</Note>}
          <div className="tw:flex tw:gap-2">
            <Button type="button" variant="primary" size="small" onClick={() => void createGroup()}>
              Create
            </Button>
            <Button
              type="button"
              variant="invisible"
              size="small"
              onClick={() => {
                setCreating(false)
                setGroupError(null)
              }}
            >
              Cancel
            </Button>
          </div>
        </>
      ) : (
        <Button
          type="button"
          variant="secondary"
          size="small"
          className="tw:self-start"
          onClick={() => setCreating(true)}
        >
          + New group
        </Button>
      )}
      {error && <Note tone="danger">{error}</Note>}
    </>
  )

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title="Invite a person"
      subtitle="An account, and the groups that decide what reaches it."
      label="Invite steps"
      steps={[
        {
          label: 'Person',
          body: person,
          validate: () => {
            const typed = email.trim()
            if (!typed) return "An email is required — it is the account's identity."
            return EMAIL_SHAPE.test(typed)
              ? null
              : 'Enter a valid email address, like name@example.com.'
          },
        },
        { label: 'Groups', body: groupStep },
      ]}
      finishLabel="Invite person"
      busyLabel="Inviting…"
      busy={busy}
      onFinish={submit}
    />
  )
}
