import { AppLink } from '../../patterns/AppLink'
import { FormGroup, Checkbox, Label, PasswordInput, Select, TextInput } from '@keboola/design'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ConfirmAction, CopyValue, Note, ResultDialog, StateView } from '../../patterns'
import type {
  AdminGroup,
  AdminUser,
  CreatedToken,
  LinkResult,
  ServiceAccount,
  TokenKind,
} from './types'

export const MIN_PASSWORD_LENGTH = 8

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

function FormDialog({ submitLabel, disabled, onSubmit, children, ...rest }: FormDialogProps) {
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

function ErrorLine({ message }: { message: string | null }) {
  return message ? <StateView state="failed" message={message} /> : null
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
    if (password.length < MIN_PASSWORD_LENGTH) {
      onInvalid(`Password must be at least ${MIN_PASSWORD_LENGTH} characters`)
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
        <Label htmlFor="set-password-input">{`New password (min ${MIN_PASSWORD_LENGTH} chars)`}</Label>
        <PasswordInput
          id="set-password-input"
          value={password}
          onValueChange={setPassword}
          autoComplete="new-password"
        />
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

function slugify(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function CreateServiceAccountDialog({
  open,
  busy,
  error,
  onCancel,
  onSubmit,
}: {
  open: boolean
  busy: boolean
  error: string | null
  onCancel: () => void
  onSubmit: (body: { name: string; slug: string }) => void
}) {
  const [name, setName] = useState('')
  const [slug, setSlug] = useState('')
  const [slugTouched, setSlugTouched] = useState(false)
  useEffect(() => {
    if (open) {
      setName('')
      setSlug('')
      setSlugTouched(false)
    }
  }, [open])
  return (
    <FormDialog
      open={open}
      title="New service account"
      body={
        <>
          Headless identity for CI and integrations. Give it access to data in{' '}
          <AppLink href="/admin/access">Access</AppLink>.
        </>
      }

      initialFocusId="sa-name"
      busy={busy}
      submitLabel="Create"
      busyLabel="Creating…"
      onCancel={onCancel}
      disabled={!name.trim() || !slug.trim()}
      onSubmit={() => onSubmit({ name: name.trim(), slug: slug.trim() })}
    >
      <FormGroup>
        <Label htmlFor="sa-name">Name</Label>
        <TextInput
          id="sa-name"
          value={name}
          placeholder="CI Bot"
          autoComplete="off"
          onValueChange={(value) => {
            setName(value)
            if (!slugTouched) setSlug(slugify(value))
          }}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sa-slug">Slug</Label>
        <TextInput
          id="sa-slug"
          value={slug}
          placeholder="ci-bot"
          autoComplete="off"
          onValueChange={(value) => {
            setSlugTouched(true)
            setSlug(value)
          }}
        />
        <FormGroup.Help>{`Its address will be ${slug || '<slug>'}@service.local`}</FormGroup.Help>
      </FormGroup>
      <ErrorLine message={error} />
    </FormDialog>
  )
}

const KIND_ITEMS = [
  { value: 'general', label: 'General (expires in 90 days)' },
  {
    value: 'telemetry',
    label: 'Session telemetry (never expires; can only send Claude Code and Codex sessions)',
  },
]

export function telemetrySetup(origin: string, token: string): string {
  return [
    'Claude Code (env in managed-settings.json):',
    `OTEL_EXPORTER_OTLP_ENDPOINT=${origin}/api/otlp`,
    `OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer ${token}`,
    '',
    'Codex (config.toml):',
    '[otel.exporter.otlp-http]',
    `endpoint = "${origin}/api/otlp/v1/logs"`,
    'protocol = "binary"',
    `headers = { "Authorization" = "Bearer ${token}" }`,
  ].join('\n')
}

export function MintTokenDialog({
  account,
  busy,
  error,
  minted,
  kind: mintedKind,
  onCancel,
  onSubmit,
}: {
  account: ServiceAccount | null
  busy: boolean
  error: string | null
  minted: CreatedToken | null
  kind: TokenKind
  onCancel: () => void
  onSubmit: (name: string, kind: TokenKind) => void
}) {
  const label = account ? account.name || account.email : ''
  const [name, setName] = useState('')
  const [kind, setKind] = useState<TokenKind>('general')
  const [missing, setMissing] = useState(false)
  useEffect(() => {
    if (account) {
      setName('')
      setKind('general')
      setMissing(false)
    }
  }, [account])
  if (account && minted) {
    return (
      <ResultDialog title="Token minted" closeLabel="Done" onClose={onCancel}>
        <p>{`For ${label}`}</p>
        <p>This secret is shown once — copy it now.</p>
        <CopyValue label="Token" value={minted.token} secret />
        {mintedKind === 'telemetry' && (
          <>
            <CopyValue label="Setup" value={telemetrySetup(window.location.origin, minted.token)} />
            <small>
              Claude Code also needs the telemetry switches (CLAUDE_CODE_ENABLE_TELEMETRY and the
              exporter settings) and Codex the [otel] table, as listed in the administrator guide
              for managed machines. Each machine also sets
              OTEL_RESOURCE_ATTRIBUTES=agnes.user=&lt;that person&apos;s e-mail&gt; so its sessions
              are attributed to them.
            </small>
          </>
        )}
      </ResultDialog>
    )
  }
  const submit = () => {
    if (!name.trim()) {
      setMissing(true)
      return
    }
    onSubmit(name.trim(), kind)
  }
  return (
    <FormDialog
      open={account !== null}
      title="Mint token"
      body={`For ${label}`}

      initialFocusId="mint-name"
      busy={busy}
      submitLabel="Mint token"
      busyLabel="Minting…"
      onCancel={onCancel}
      onSubmit={submit}
    >
      <FormGroup>
        <Label htmlFor="mint-name">Token name</Label>
        <TextInput id="mint-name" value={name} autoComplete="off" onValueChange={setName} />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="mint-kind">Kind</Label>
        <Select
          id="mint-kind"
          items={KIND_ITEMS}
          value={kind}
          onValueChange={(value) => {
            const next = value as TokenKind
            setKind(next)
            if (next === 'telemetry' && !name.trim()) setName(`telemetry · ${label}`)
          }}
        />
      </FormGroup>
      <ErrorLine message={missing && !name.trim() ? 'A token name is required.' : error} />
    </FormDialog>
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
  groups: AdminGroup[] | undefined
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
      disabled={groups === undefined || initial === undefined}
      onSubmit={() => onSubmit(checked.length > 0 ? checked : null)}
    >
      {groups === undefined ? (
        <StateView state="loading" message="Loading groups…" />
      ) : groups.length === 0 ? (
        <StateView state="empty" message="No groups yet." />
      ) : (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
          {groups.map((group) => (
            <li key={group.id}>
              <Checkbox
                checked={checked.includes(group.id)}
                onCheckedChange={(on) => toggle(group.id, on === true)}
              >
                {group.name}
              </Checkbox>
            </li>
          ))}
        </ul>
      )}
      <ErrorLine message={error} />
    </FormDialog>
  )
}
