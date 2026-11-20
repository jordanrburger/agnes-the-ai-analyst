import { Badge, Button, FormGroup, Label, PasswordInput, RadioGroup } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { AppLink, ChatCard, ChatCardActions, ChatCardHead, Note } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { toast } from '../../patterns/toast'
import type { AppSecretCard, AppSecretSaved, SettingsChangesClient, TokenKind } from './api'

type KindCopy = { kind: TokenKind; title: string; tag?: string; description: string; owner: string }

const KIND: Record<TokenKind, KindCopy> = {
  service: {
    kind: 'service',
    title: 'A service token',
    tag: 'Recommended',
    description:
      'It belongs to a team or a technical account, not to one person, so the app keeps working when people leave.',
    owner: 'Team or technical account that owns it',
  },
  personal: {
    kind: 'personal',
    title: 'A personal access token',
    description:
      'The app acts as this person, and it stops working when they leave or lose access.',
    owner: 'Whose token it is',
  },
}

const KINDS: readonly KindCopy[] = [KIND.service, KIND.personal]

type Field = 'owner' | 'value' | 'card'

const ERRORS: Record<string, { field: Field; text: string }> = {
  forbidden: {
    field: 'card',
    text: 'Only the app’s owner, a collaborator or an admin can do this. Ask one of them.',
  },
  token_owner_contains_secret: {
    field: 'owner',
    text: 'This field holds the token. Type who owns it instead.',
  },
  secret_value_too_large: { field: 'value', text: 'The value is longer than 8 KiB.' },
  too_many_secrets: {
    field: 'card',
    text: 'The app already has 64 secrets. Remove one on the app’s page first.',
  },
  vault_key_not_configured: {
    field: 'card',
    text: 'Agnes cannot store secrets until an admin sets its vault key.',
  },
  operation_in_progress: {
    field: 'card',
    text: 'The app is busy with another change. Try again in a moment.',
  },
  data_app_not_found: { field: 'card', text: 'The app no longer exists.' },
}

const FAILED = { field: 'card' as Field, text: 'That didn’t work. Try again.' }

const failureOf = (error: unknown): { field: Field; text: string } => {
  const detail = (error as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return ERRORS[detail.split(':')[0] ?? ''] ?? FAILED
  if (detail && typeof detail === 'object' && 'message' in detail && detail.message) {
    return { field: 'card', text: String(detail.message) }
  }
  return FAILED
}

type Step = 'closed' | 'form' | 'saved' | 'deployed'

export function AppSecretOfferCard({
  card,
  client,
}: {
  card: AppSecretCard
  client: SettingsChangesClient
}) {
  const ids = { value: useId(), owner: useId() }
  const [step, setStep] = useState<Step>('closed')
  const [kind, setKind] = useState<TokenKind>('service')
  const [owner, setOwner] = useState('')
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<{ field: Field; text: string } | null>(null)
  const [saved, setSaved] = useState<AppSecretSaved | null>(null)
  const live = useQuery({
    queryKey: ['data-app-secrets', card.app_slug],
    queryFn: () => client.appSecrets(card),
    retry: false,
  })
  const chosen = KIND[kind]
  const stored =
    saved !== null ||
    (live.data ? live.data.secrets.some((entry) => entry.name === card.name) : card.stored)
  const run = <T,>(work: () => Promise<T>, done: (result: T) => void) => {
    setBusy(true)
    setError(null)
    work().then(
      (result) => {
        setBusy(false)
        done(result)
      },
      (failure: unknown) => {
        setBusy(false)
        setError(failureOf(failure))
      },
    )
  }
  const save = () =>
    run(
      () => client.setAppSecret(card, { value, tokenKind: kind, tokenOwner: owner.trim() }),
      (result) => {
        setValue('')
        setSaved(result)
        setStep('saved')
        toast.success(`${card.name} saved.`)
      },
    )
  const deploy = () =>
    run(
      () => client.deployApp(card),
      () => {
        setStep('deployed')
        toast.success(`${card.app_name} is being deployed.`)
      },
    )
  const missing = !owner.trim()
    ? 'Say who owns the token first.'
    : !value
      ? 'Type the secret first.'
      : undefined
  return (
    <ChatCard label={`Secret ${card.name} of ${card.app_name}`}>
      <ChatCardHead
        title={`${card.app_name}: ${card.name}`}
        sub={stored ? 'Stored. Saving a new value replaces it.' : 'Not set yet.'}
      />
      {step === 'closed' && (
        <ChatCardActions note="The form sends the value from your browser straight to the app’s encrypted secrets. It never goes into this chat or to the assistant.">
          <Button type="button" size="small" onClick={() => setStep('form')}>
            Open secure form
          </Button>
        </ChatCardActions>
      )}
      {step === 'form' && (
        <form
          className="tw:flex tw:flex-col tw:gap-3"
          onSubmit={(event) => {
            event.preventDefault()
            if (!missing) save()
          }}
        >
          <RadioGroup<TokenKind>
            variant="radio-block"
            orientation="vertical"
            aria-label="Whose token it is"
            value={kind}
            disabled={busy}
            onValueChange={setKind}
          >
            {KINDS.map((option) => (
              <RadioGroup.Item
                key={option.kind}
                value={option.kind}
                description={option.description}
              >
                {option.title}
                {option.tag && (
                  <>
                    {' '}
                    <Badge variant="pill" color="green-inverse">
                      {option.tag}
                    </Badge>
                  </>
                )}
              </RadioGroup.Item>
            ))}
          </RadioGroup>
          <FormGroup state={error?.field === 'owner' ? 'error' : undefined}>
            <Label htmlFor={ids.owner}>{chosen.owner}</Label>
            <FormGroup.TextInput
              id={ids.owner}
              maxLength={120}
              value={owner}
              onValueChange={setOwner}
            />
            {error?.field === 'owner' && <FormGroup.Error>{error.text}</FormGroup.Error>}
          </FormGroup>
          {kind === 'personal' && (
            <Note tone="warn">
              {`${card.app_name} will act as ${owner.trim() || 'this person'}. When they leave or lose access, it stops working until someone replaces the token.`}
            </Note>
          )}
          <FormGroup state={error?.field === 'value' ? 'error' : undefined}>
            <Label htmlFor={ids.value}>{card.name}</Label>
            <PasswordInput
              id={ids.value}
              autoComplete="off"
              value={value}
              onChange={(event) => setValue(event.target.value)}
            />
            {error?.field === 'value' && <FormGroup.Error>{error.text}</FormGroup.Error>}
          </FormGroup>
          <LeaveGuard dirty={value !== '' || owner.trim() !== ''} />
          <ChatCardActions note="The audit log records who set it and who owns the token, never the value.">
            <Button
              type="button"
              size="small"
              variant="invisible"
              disabled={busy}
              onClick={() => {
                setValue('')
                setError(null)
                setStep('closed')
              }}
            >
              Cancel
            </Button>
            <Button type="submit" size="small" disabled={busy} disabledReason={missing}>
              {stored ? 'Replace' : 'Save'}
            </Button>
          </ChatCardActions>
        </form>
      )}
      {step === 'saved' && (
        <ChatCardActions
          note={
            saved?.redeploy_required
              ? `Saved. ${card.app_name} keeps the old value until it is redeployed.`
              : `Saved. ${card.app_name} gets it on its next deploy.`
          }
        >
          <Button type="button" size="small" disabled={busy} onClick={deploy}>
            {saved?.redeploy_required ? 'Redeploy now' : 'Deploy now'}
          </Button>
        </ChatCardActions>
      )}
      {step === 'deployed' && (
        <ChatCardActions
          note={`Deploy started. ${card.app_name} reads ${card.name} once it is up.`}
        >
          <AppLink href={`/apps/detail/${encodeURIComponent(card.app_slug)}`} external>
            Open the app’s page
          </AppLink>
        </ChatCardActions>
      )}
      {error?.field === 'card' && (
        <Note tone="neutral" icon="danger">
          {error.text}
        </Note>
      )}
    </ChatCard>
  )
}
