import { Button, FormGroup, Label, PasswordInput, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import type { SecretCard, SettingsChangesClient } from './api'

const TOKEN_DAYS = 90

const reposOf = (text: string): string[] =>
  text
    .split(/[\s,]+/)
    .map((repo) => repo.trim())
    .filter(Boolean)

export function SecretForm({
  card,
  client,
  busy,
  run,
}: {
  card: SecretCard
  client: SettingsChangesClient
  busy: boolean
  run: (work: () => Promise<string | null>, done: string) => void
}) {
  const ids = { value: useId(), repos: useId(), name: useId() }
  const [value, setValue] = useState('')
  const [repos, setRepos] = useState('')
  const [name, setName] = useState('')
  const [removing, setRemoving] = useState(false)
  if (card.kind === 'trigger_secret') {
    return (
      <div>
        <Button
          type="button"
          size="small"
          disabled={busy}
          onClick={() => run(() => client.rotateTriggerSecret(card), 'New secret made.')}
        >
          Make a new secret
        </Button>
      </div>
    )
  }
  if (card.kind === 'agent_token') {
    return (
      <form
        className="tw:flex tw:flex-col tw:gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          run(() => client.createToken(card, name.trim(), TOKEN_DAYS), 'Agent token created.')
        }}
      >
        <FormGroup>
          <Label htmlFor={ids.name}>Token name</Label>
          <TextInput id={ids.name} value={name} onChange={(event) => setName(event.target.value)} />
        </FormGroup>
        <LeaveGuard dirty={name.trim() !== ''} />
        <div>
          <Button
            type="submit"
            size="small"
            disabled={busy}
            disabledReason={name.trim() ? undefined : 'Name the token first.'}
          >
            Create token
          </Button>
        </div>
      </form>
    )
  }
  return (
    <form
      className="tw:flex tw:flex-col tw:gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        run(async () => {
          await client.setCredential(card, value, reposOf(repos))
          setValue('')
          setRepos('')
          return null
        }, 'Saved. The agent uses it from now on.')
      }}
    >
      <FormGroup>
        <Label htmlFor={ids.value}>{card.label}</Label>
        <PasswordInput
          id={ids.value}
          autoComplete="off"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </FormGroup>
      {card.kind === 'git' && (
        <FormGroup>
          <Label htmlFor={ids.repos}>Repositories it may use (owner/repo or owner/*)</Label>
          <TextInput
            id={ids.repos}
            value={repos}
            onChange={(event) => setRepos(event.target.value)}
          />
        </FormGroup>
      )}
      <LeaveGuard dirty={value !== '' || repos.trim() !== ''} />
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          type="submit"
          size="small"
          disabled={busy}
          disabledReason={value ? undefined : 'Type the secret first.'}
        >
          Save
        </Button>
        {card.stored && (
          <Button
            type="button"
            size="small"
            variant="secondary"
            disabled={busy}
            onClick={() => setRemoving(true)}
          >
            Remove
          </Button>
        )}
      </div>
      <ConfirmAction
        open={removing}
        title={`Remove the ${card.label}?`}
        body="The stored secret is deleted. From the next run the agent works without it."
        confirmLabel="Remove"
        busy={busy}
        onCancel={() => setRemoving(false)}
        onConfirm={() => {
          setRemoving(false)
          run(async () => {
            await client.removeCredential(card)
            return null
          }, 'Removed.')
        }}
      />
    </form>
  )
}
