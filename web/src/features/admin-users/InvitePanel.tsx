import { Button, Checkbox, Label, SearchInput, TextInput } from '@keboola/design'
import { useState } from 'react'
import { Note, PanelSteps, SidePanel, StateView } from '../../patterns'
import { foldAccents, plural } from './format'
import type { AdminGroup } from './types'

const STEPS = ['Person', 'Groups'] as const
const SEARCH_THRESHOLD = 6

export interface InviteForm {
  email: string
  name: string
  sendInvite: boolean
  groupIds: string[]
}

export interface InvitePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  groups: { data: AdminGroup[] | undefined; isPending: boolean; isError: boolean }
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
  return group.description || plural(group.member_count ?? 0, 'member', 'members')
}

function matches(group: AdminGroup, term: string): boolean {
  const haystack = foldAccents(`${group.name} ${group.description ?? ''}`)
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
  const [step, setStep] = useState(0)
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [sendInvite, setSendInvite] = useState(true)
  const [picked, setPicked] = useState<string[]>([])
  const [search, setSearch] = useState('')
  const [emailError, setEmailError] = useState<string | null>(null)
  const [added, setAdded] = useState<AdminGroup[]>([])
  const [creating, setCreating] = useState(false)
  const [newName, setNewName] = useState('')
  const [groupError, setGroupError] = useState<string | null>(null)
  const [groupNote, setGroupNote] = useState<string | null>(null)

  const reset = () => {
    setStep(0)
    setEmail('')
    setName('')
    setSendInvite(true)
    setPicked([])
    setSearch('')
    setEmailError(null)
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

  const goToGroups = () => {
    if (!email.trim()) {
      setEmailError("An email is required — it is the account's identity.")
      return
    }
    setEmailError(null)
    setStep(1)
  }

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

  const footer =
    step === 0 ? (
      <>
        <Button type="button" variant="invisible" onClick={() => onOpenChange(false)}>
          Cancel
        </Button>
        <Button type="button" variant="primary" onClick={goToGroups}>
          Continue
        </Button>
      </>
    ) : (
      <>
        <Button type="button" variant="secondary" onClick={() => setStep(0)} disabled={busy}>
          Back
        </Button>
        <Button
          type="button"
          variant="invisible"
          onClick={() => onOpenChange(false)}
          disabled={busy}
        >
          Cancel
        </Button>
        <Button type="button" variant="primary" onClick={submit} disabled={busy}>
          {busy ? 'Inviting…' : 'Invite person'}
        </Button>
      </>
    )

  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="Invite a person"
      subtitle="An account, and the groups that decide what reaches it."
      footer={footer}
    >
      <PanelSteps label="Invite steps" steps={STEPS} current={step} />
      {step === 0 ? (
        <>
          <Label htmlFor="invite-email">Email</Label>
          <TextInput
            id="invite-email"
            type="email"
            value={email}
            autoComplete="off"
            onValueChange={setEmail}
            onKeyDown={(event) => {
              if (event.key === 'Enter') goToGroups()
            }}
          />
          {emailError && <StateView state="failed" message={emailError} />}
          <Label htmlFor="invite-name">Name (optional)</Label>
          <TextInput
            id="invite-name"
            value={name}
            placeholder="Defaults to the part before the @"
            autoComplete="off"
            onValueChange={setName}
          />
          <Checkbox checked={sendInvite} onCheckedChange={(on) => setSendInvite(on === true)}>
            Send an invitation link
          </Checkbox>
        </>
      ) : (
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
            <StateView
              state="failed"
              message="Could not load groups — you can still invite this person and add groups on their page."
            />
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
                    aria-label={`Join ${group.name}`}
                    checked={picked.includes(group.id)}
                    description={groupSub(group)}
                    onCheckedChange={(on) =>
                      setPicked((current) =>
                        on === true
                          ? [...current, group.id]
                          : current.filter((x) => x !== group.id),
                      )
                    }
                  >
                    {group.name}
                    {group.name !== 'Admin' &&
                      ` · ${plural(group.grant_count ?? 0, 'resource', 'resources')}`}
                  </Checkbox>
                </li>
              ))}
            </ul>
          )}
          {groupNote && <Note tone="neutral">{groupNote}</Note>}
          {creating ? (
            <>
              <Label htmlFor="invite-new-group">New group name</Label>
              <TextInput
                id="invite-new-group"
                value={newName}
                autoComplete="off"
                onValueChange={setNewName}
              />
              {groupError && <StateView state="failed" message={groupError} />}
              <Button
                type="button"
                variant="primary"
                size="small"
                onClick={() => void createGroup()}
              >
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
            </>
          ) : (
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => setCreating(true)}
            >
              + New group
            </Button>
          )}
          {error && <StateView state="failed" message={error} />}
        </>
      )}
    </SidePanel>
  )
}
