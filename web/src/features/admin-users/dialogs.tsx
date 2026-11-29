import { FormGroup, Checkbox, Label, PasswordInput } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import {
  ConfirmAction,
  CopyValue,
  LoadFailed,
  Note,
  ResultDialog,
  StateView,
  type FailedQuery,
} from '../../patterns'
import { MIN_PASSWORD_LENGTH, passwordTooShort } from '../password/policy'
import type { AdminGroup, AdminUser, LinkResult, ServiceAccount } from './types'

interface FormDialogProps {
  open: boolean
  title: string
  body?: ReactNode
  children: ReactNode
  busy: boolean
  submitLabel: string
  busyLabel: string
  disabled?: boolean
  initialFocusId?: string
  onCancel: () => void
  onSubmit: () => void
}

export function FormDialog({
  submitLabel,
  disabled,
  onSubmit,
  children,
  ...rest
}: FormDialogProps) {
  return (
    <ConfirmAction
      {...rest}
      tone="primary"
      confirmLabel={submitLabel}
      confirmDisabled={disabled}
      onConfirm={onSubmit}
    >
      {children}
    </ConfirmAction>
  )
}

export function ErrorLine({ message }: { message: string | null }) {
  return message ? <Note tone="danger">{message}</Note> : null
}

export function SetPasswordDialog({
  user,
  busy,
  onCancel,
  onSubmit,
  onInvalid,
}: {
  user: AdminUser | null
  busy: boolean
  onCancel: () => void
  onSubmit: (user: AdminUser, password: string) => void
  onInvalid: (message: string) => void
}) {
  const [password, setPassword] = useState('')
  useEffect(() => {
    if (user) setPassword('')
  }, [user])
  const submit = () => {
    if (!user) return
    if (passwordTooShort(password)) {
      onInvalid(
        `Password must be at least ${MIN_PASSWORD_LENGTH} characters, not counting spaces at the start or end`,
      )
      return
    }
    onSubmit(user, password)
  }
  return (
    <FormDialog
      open={user !== null}
      title="Set password"
      body={user ? `For ${user.email}` : undefined}

      initialFocusId="set-password-input"
      busy={busy}
      submitLabel="Set password"
      busyLabel="Saving…"
      onCancel={onCancel}
      onSubmit={submit}
    >
      <FormGroup>
        <Label htmlFor="set-password-input">New password</Label>
        <PasswordInput
          id="set-password-input"
          value={password}
          onValueChange={setPassword}
          autoComplete="new-password"
          aria-describedby="set-password-help"
        />
        <FormGroup.Help id="set-password-help">{`At least ${MIN_PASSWORD_LENGTH} characters, not counting spaces at the start or end.`}</FormGroup.Help>
      </FormGroup>
    </FormDialog>
  )
}

export function LinkDialog({
  result,
  onClose,
}: {
  result: LinkResult | null
  onClose: () => void
}) {
  if (!result) return null
  const sentNote =
    result.kind === 'reset'
      ? 'Email sent. Copy the link below only if you need to deliver it manually.'
      : 'Invitation email sent. Copy the link below only if you need to deliver it manually.'
  return (
    <ResultDialog title={result.title} onClose={onClose}>
      <p>{`For ${result.email}`}</p>
      {result.emailSent ? (
        <p>{sentNote}</p>
      ) : (
        <Note tone="warn">
          Email transport not configured — copy this link and send it to the user directly.
        </Note>
      )}
      <CopyValue label="Link" value={result.url} />
    </ResultDialog>
  )
}

export function AudienceDialog({
  account,
  groups,
  initial,
  busy,
  error,
  onCancel,
  onSubmit,
}: {
  account: ServiceAccount | null
  groups: FailedQuery & { data: AdminGroup[] | undefined; isError: boolean }
  initial: string[] | undefined
  busy: boolean
  error: string | null
  onCancel: () => void
  onSubmit: (groupIds: string[] | null) => void
}) {
  const [checked, setChecked] = useState<string[]>([])
  const editedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!account) {
      editedFor.current = null
      return
    }
    if (initial === undefined || editedFor.current === account.id) return
    setChecked(initial)
  }, [account, initial])
  const toggle = (id: string, on: boolean) => {
    editedFor.current = account?.id ?? null
    setChecked((current) => (on ? [...current, id] : current.filter((x) => x !== id)))
  }
  return (
    <FormDialog
      open={account !== null}
      title="Artifact audience"
      body={
        <>
          {account ? `For ${account.name || account.email}. ` : ''}
          Groups an Artifact may be shared with while still using this account as its live-data
          identity. Leave every group unchecked to keep this account out of the Artifacts Data
          panel&apos;s backing-account picker entirely.
        </>
      }

      busy={busy}
      submitLabel="Save"
      busyLabel="Saving…"
      onCancel={onCancel}
      disabled={groups.data === undefined || initial === undefined}
      onSubmit={() => onSubmit(checked.length > 0 ? checked : null)}
    >
      {groups.isError ? (
        <LoadFailed what="the groups" query={groups} />
      ) : groups.data === undefined ? (
        <StateView state="loading" message="Loading groups…" />
      ) : groups.data.length === 0 ? (
        <StateView state="empty" message="No groups yet." />
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {groups.data.map((group) => (
            <li key={group.id}>
              <Checkbox
                checked={checked.includes(group.id)}
                onCheckedChange={(on) => toggle(group.id, on === true)}
              >
                {group.display_name || group.name}
              </Checkbox>
            </li>
          ))}
        </ul>
      )}
      <ErrorLine message={error} />
    </FormDialog>
  )
}
