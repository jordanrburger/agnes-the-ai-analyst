import { Button, FormGroup, Label, Select, TextInput, Tooltip } from '@keboola/design'
import { Mail } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState } from 'react'
import { ApiError } from '../../api/errors'
import { humanError, placeErrors } from '../../api/errorMessages'
import { ConfirmAction, ListRow, Note, StateView, useSectionSubheadingTag } from '../../patterns'
import { dateTime, relativeAgo } from '../../patterns/moment'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type ArtifactGuest } from './api'

type Role = ArtifactGuest['role']

const ROLES: { value: Role; label: string; hint: string }[] = [
  { value: 'read', label: 'Reader', hint: 'Reads the artifact' },
  { value: 'contribute', label: 'Commenter', hint: 'Reads and comments' },
]

const VALIDITY = [7, 30, 90, 365].map((days) => ({
  value: String(days),
  label: pluralize(days, 'day'),
}))

const INVITE_FIELDS = { email: ['invalid_email'], name: ['invalid_name'] } as const

export function guestErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      const message = (detail as { message: unknown }).message
      if (typeof message === 'string' && message.trim()) {
        const text = message.charAt(0).toUpperCase() + message.slice(1)
        return /[.!?]$/.test(text) ? text : `${text}.`
      }
    }
  }
  return humanError(error)
}

const DAY_MS = 86_400_000

const HEADING = 'tw:m-0 tw:text-base tw:font-semibold section-subheading'

export function extendedDays(
  expiresAt: string,
  days: number,
  maxDays: number,
  now: number = Date.now(),
): number | null {
  const current = new Date(expiresAt).getTime()
  const left = Math.max(0, Math.ceil((current - now) / DAY_MS))
  const target = Math.min(maxDays, left + days)
  return now + target * DAY_MS > current ? target : null
}

function roleWord(role: Role): string {
  return ROLES.find((item) => item.value === role)?.label ?? role
}

export function guestSub(guest: ArtifactGuest): string {
  const parts = [guest.email]
  if (guest.status === 'live') parts.push(`access until ${dateTime(guest.expires_at)}`)
  else if (guest.status === 'expired') parts.push(`access ended ${dateTime(guest.expires_at)}`)
  else parts.push(`removed ${dateTime(guest.removed_at ?? guest.expires_at)}`)
  parts.push(
    guest.last_sign_in_at ? `signed in ${relativeAgo(guest.last_sign_in_at)}` : 'not signed in yet',
  )
  if (guest.invited_by.name) parts.push(`invited by ${guest.invited_by.name}`)
  return parts.join(' · ')
}

export function guestsWarning(commentsVisible: boolean): string {
  return commentsVisible
    ? 'Guests see every comment on this artifact, including earlier and resolved threads, because comments are visible to everyone who can open it. Each time a guest opens the artifact, the read is recorded under their name.'
    : 'Guests see only the comment threads they start, because comments are not visible to everyone who can open it. Each time a guest opens the artifact, the read is recorded under their name.'
}

type Pending = { kind: 'remove'; guest: ArtifactGuest } | null

export interface GuestsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  onDirtyChange?: (dirty: boolean) => void
}

export function GuestsSection({ client, artifactId, onDirtyChange }: GuestsSectionProps) {
  const ids = { email: useId(), name: useId(), role: useId(), validity: useId() }
  const Heading = useSectionSubheadingTag()
  const queryClient = useQueryClient()
  const [email, setEmail] = useState('')
  const [name, setName] = useState('')
  const [role, setRole] = useState<Role>('read')
  const [validity, setValidity] = useState('30')
  const [pending, setPending] = useState<Pending>(null)
  const dirty = email.trim() !== '' || name.trim() !== ''
  useEffect(() => onDirtyChange?.(dirty), [dirty, onDirtyChange])
  const list = useQuery({
    queryKey: KEYS.guests(artifactId),
    queryFn: () => client.guests(artifactId),
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS.guests(artifactId) })
    void queryClient.invalidateQueries({ queryKey: KEYS.context(artifactId) })
  }
  const invite = useMutation({
    mutationFn: () =>
      client.inviteGuest(artifactId, {
        email: email.trim(),
        name: name.trim(),
        role,
        days: Number(validity),
      }),
    onSuccess: (guest) => {
      toast.success(`Invited ${guest.name}. An email is on its way to ${guest.email}.`)
      setEmail('')
      setName('')
      refresh()
    },
  })
  const update = useMutation({
    mutationFn: (change: { guest: ArtifactGuest; role?: Role; days?: number }) =>
      client.updateGuest(artifactId, change.guest.id, {
        role: change.role ?? null,
        days: change.days ?? null,
      }),
    onSuccess: (guest, change) => {
      toast.success(
        change.role
          ? `${guest.name} is now a ${roleWord(guest.role)}. They sign in again.`
          : `${guest.name} has access until ${dateTime(guest.expires_at)}.`,
      )
      refresh()
    },
    onError: (error) => toast.error(guestErrorText(error)),
  })
  const remove = useMutation({
    mutationFn: (guest: ArtifactGuest) => client.removeGuest(artifactId, guest.id),
    onSuccess: (_result, guest) => {
      toast.success(`${guest.name} was removed. Their access has ended.`)
      setPending(null)
      refresh()
    },
  })
  const data = list.data
  const refusal = data?.invite_unavailable ?? null
  const blocked = data?.update_unavailable ?? null
  const placed = placeErrors(invite.error, INVITE_FIELDS)
  const emailProblem = placed.at('email')
  const nameProblem = placed.at('name')
  const inviteProblem = placed.rest ? guestErrorText(invite.error) : null
  const missing = !email.trim()
    ? 'Enter the guest’s email.'
    : !name.trim()
      ? 'Enter the guest’s name.'
      : undefined
  const busyRow = (guest: ArtifactGuest) =>
    (update.isPending && update.variables?.guest.id === guest.id) ||
    (remove.isPending && remove.variables?.id === guest.id)
  const extendDays = data?.default_days ?? 30
  const maxDays = data?.max_days ?? 365

  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
      <Heading className={HEADING}>Guests</Heading>
      <p className="tw:m-0 tw:text-muted-foreground">
        People outside your organization, invited by email to this artifact only. They sign in with
        a code sent to that email and never get an account.
      </p>
      {list.isPending ? (
        <StateView state="loading" message="Loading guests" />
      ) : list.isError ? (
        <StateView
          state="failed"
          message={`Guests could not be loaded. ${guestErrorText(list.error)}`}
          action={
            <Button variant="secondary" onClick={() => void list.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <>
          {data && data.data.length === 0 && (
            <p className="tw:m-0 tw:text-muted-foreground">No guests yet.</p>
          )}
          {data?.data.map((guest) => {
            const live = guest.status === 'live'
            const busy = busyRow(guest)
            const extendBy = extendedDays(guest.expires_at, extendDays, maxDays)
            return (
              <ListRow
                key={guest.id}
                interactive={false}
                title={`${guest.name} · ${roleWord(guest.role)}`}
                sub={guestSub(guest)}
                muted={!live}
                mark={<Mail size={16} aria-hidden />}
                action={
                  guest.status === 'removed' ? undefined : (
                    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
                      <Tooltip
                        tooltip={
                          blocked
                            ? blocked.message
                            : busy
                              ? 'Wait until saving finishes.'
                              : undefined
                        }
                      >
                        <div className="tw:w-36">
                          <Select
                            aria-label={`Role for ${guest.name}`}
                            items={ROLES}
                            value={guest.role}
                            disabled={busy || !!blocked}
                            onValueChange={(value) => {
                              if (
                                (value === 'read' || value === 'contribute') &&
                                value !== guest.role
                              )
                                update.mutate({ guest, role: value })
                            }}
                          />
                        </div>
                      </Tooltip>
                      <Button
                        variant="secondary"
                        size="small"
                        disabled={busy || !!blocked || extendBy === null}
                        disabledReason={
                          blocked
                            ? blocked.message
                            : busy
                              ? 'Wait until saving finishes.'
                              : extendBy === null
                                ? `Access already lasts the longest allowed, ${pluralize(maxDays, 'day')}.`
                                : undefined
                        }
                        onClick={() =>
                          extendBy !== null && update.mutate({ guest, days: extendBy })
                        }
                      >
                        {`Extend ${pluralize(extendDays, 'day')}`}
                      </Button>
                      <Button
                        variant="danger"
                        size="small"
                        disabled={busy}
                        disabledReason={busy ? 'Wait until saving finishes.' : undefined}
                        onClick={() => {
                          remove.reset()
                          setPending({ kind: 'remove', guest })
                        }}
                      >
                        Remove
                      </Button>
                    </div>
                  )
                }
              />
            )
          })}
          {refusal ? (
            <Note tone="neutral">You cannot invite guests: {refusal.message}</Note>
          ) : (
            data && (
              <div className="tw:flex tw:flex-col tw:gap-2">
                <Heading className={HEADING}>Invite a guest</Heading>
                <Note tone="warn">{guestsWarning(data.comments_visible)}</Note>
                <div className="tw:grid tw:gap-2 tw:sm:grid-cols-2">
                  <FormGroup>
                    <Label htmlFor={ids.email}>Email</Label>
                    <TextInput
                      id={ids.email}
                      type="email"
                      autoComplete="off"
                      value={email}
                      maxLength={254}
                      onValueChange={setEmail}
                    />
                    {emailProblem && <FormGroup.Error role="alert">{emailProblem}</FormGroup.Error>}
                  </FormGroup>
                  <FormGroup>
                    <Label htmlFor={ids.name}>Name</Label>
                    <TextInput
                      id={ids.name}
                      autoComplete="off"
                      value={name}
                      maxLength={120}
                      onValueChange={setName}
                    />
                    <FormGroup.Help>Shown next to their comments, with “(guest)”.</FormGroup.Help>
                    {nameProblem && <FormGroup.Error role="alert">{nameProblem}</FormGroup.Error>}
                  </FormGroup>
                  <FormGroup>
                    <Label id={ids.role}>Role</Label>
                    <Select
                      aria-labelledby={ids.role}
                      items={ROLES}
                      value={role}
                      onValueChange={(value) => {
                        if (value === 'read' || value === 'contribute') setRole(value)
                      }}
                    />
                  </FormGroup>
                  <FormGroup>
                    <Label id={ids.validity}>Access lasts</Label>
                    <Select
                      aria-labelledby={ids.validity}
                      items={VALIDITY}
                      value={validity}
                      onValueChange={(value) => value && setValidity(value)}
                    />
                  </FormGroup>
                </div>
                {inviteProblem && (
                  <Note tone="danger" role="alert">
                    {inviteProblem}
                  </Note>
                )}
                <div>
                  <Button
                    disabled={invite.isPending || !!missing}
                    disabledReason={invite.isPending ? 'Sending the invitation.' : missing}
                    onClick={() => invite.mutate()}
                  >
                    {invite.isPending ? 'Inviting…' : 'Invite guest'}
                  </Button>
                </div>
              </div>
            )
          )}
        </>
      )}
      {pending && (
        <ConfirmAction
          open
          tone="danger"
          title={`Remove ${pending.guest.name}?`}
          body={`${pending.guest.name} (${pending.guest.email}) loses access to this artifact at once and is signed out. Their comments stay. To let them back in, invite them again.`}
          confirmLabel="Remove guest"
          busy={remove.isPending}
          error={remove.error ? guestErrorText(remove.error) : undefined}
          onCancel={() => setPending(null)}
          onConfirm={() => remove.mutate(pending.guest)}
        />
      )}
    </div>
  )
}
