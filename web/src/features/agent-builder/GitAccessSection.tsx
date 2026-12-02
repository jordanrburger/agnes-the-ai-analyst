import { Button, FileUpload, FormGroup, Label, PasswordInput, Select } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ConfirmAction, Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import { formatTimestamp } from '../../patterns/timeFormat'
import { toast } from '../../patterns/toast'
import { ChipField } from './ChipField'
import {
  MESSAGES,
  addChips,
  loadFailure,
  loadFailureSummary,
  mutationError,
  type Credential,
} from '../agent-settings/autonomyModel'
import { SectionLoadFailure, type SectionChrome } from './SectionLoadFailure'
import { autonomyKey, type Autonomy } from '../agent-settings/useAutonomy'

const GIT_HOST = 'github.com'

interface TokenDraft {
  value: string
  repos: string[]
  reposDraft: string
}

const blankDraft = (repos: string[] = []): TokenDraft => ({ value: '', repos, reposDraft: '' })

const allowedRepos = (credential: Credential): string[] => {
  const repos = credential.config.allowed_repos
  return Array.isArray(repos)
    ? repos.filter((repo): repo is string => typeof repo === 'string')
    : []
}

interface GitHubApp {
  app_id: string | number
  installation_id: number
}

const githubAppOf = (credential: Credential): GitHubApp | null => {
  const app = credential.config.github_app as Record<string, unknown> | null | undefined
  if (!app || typeof app !== 'object') return null
  const { app_id, installation_id } = app
  if (
    (typeof app_id !== 'string' && typeof app_id !== 'number') ||
    typeof installation_id !== 'number'
  )
    return null
  return { app_id, installation_id }
}

const credentialKey = (credential: Credential) => `${credential.kind}:${credential.ref}`

function useStoreToken(autonomy: Autonomy) {
  const queryClient = useQueryClient()
  const id = autonomy.target?.id ?? ''
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const store = async (
    ref: string,
    draft: TokenDraft,
    copy: { emptyRepos: string; fallback: string; done: string },
    githubApp?: GitHubApp,
  ): Promise<boolean> => {
    const repos = addChips(draft.repos, draft.reposDraft)
    if (!draft.value) {
      setError(MESSAGES.value_required ?? '')
      return false
    }
    if (!repos.length) {
      setError(copy.emptyRepos)
      return false
    }
    setBusy(true)
    setError('')
    try {
      await autonomy.client.putCredential(
        id,
        'git',
        ref,
        draft.value,
        repos,
        githubApp ? { ...githubApp } : undefined,
      )
      toast.success(copy.done)
      await queryClient.invalidateQueries({ queryKey: autonomyKey(id, 'credentials') })
      return true
    } catch (failure) {
      setError(mutationError(failure, copy.fallback))
      return false
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, store }
}

function TokenFields({
  draft,
  onChange,
  valueLabel,
  valuePlaceholder,
  reposLabel,
  disabled,
  keyFile = false,
}: {
  draft: TokenDraft
  onChange: (next: TokenDraft) => void
  valueLabel: string
  valuePlaceholder?: string
  reposLabel: string
  disabled: boolean
  keyFile?: boolean
}) {
  const id = useId()
  const [file, setFile] = useState<File | null>(null)
  const [rejected, setRejected] = useState<string[]>([])
  const choose = (chosen: File | null) => {
    setFile(chosen)
    setRejected([])
    if (!chosen) {
      onChange({ ...draft, value: '' })
      return
    }
    chosen
      .text()
      .then((value) => {
        if (!value.trim()) setRejected([`${chosen.name} is empty. Choose the key file again.`])
        onChange({ ...draft, value: value.trim() ? value : '' })
      })
      .catch(() => {
        setRejected([`Could not read ${chosen.name}. Choose the key file again.`])
        onChange({ ...draft, value: '' })
      })
  }
  return (
    <>
      <ChipField
        label={reposLabel}
        values={draft.repos}
        draft={draft.reposDraft}
        placeholder="e.g. acme/api"
        busy={disabled}
        onChange={(repos, reposDraft) => onChange({ ...draft, repos, reposDraft })}
      />
      <FormGroup>
        <Label htmlFor={id}>{valueLabel}</Label>
        {keyFile ? (
          <>
            <FileUpload
              accept={{ 'application/x-pem-file': ['.pem'] }}
              maxFiles={1}
              multiple={false}
              disabled={disabled}
              onFilesChange={(chosen) => {
                if (chosen.length > 0) choose(chosen[0] ?? null)
              }}
              onFilesRejected={(rejections) => {
                choose(null)
                setRejected(
                  rejections.map((rejection) => `${rejection.file.name} is not a .pem key file.`),
                )
              }}
            >
              <FileUpload.DropZone inputId={id} />
              {file && draft.value && (
                <FileUpload.FileList files={[file]} onRemove={() => choose(null)} />
              )}
            </FileUpload>
            <FormGroup.Error errors={rejected} />
          </>
        ) : (
          <PasswordInput
            id={id}
            value={draft.value}
            autoComplete="new-password"
            placeholder={valuePlaceholder}
            disabled={disabled}
            onValueChange={(value) => onChange({ ...draft, value })}
          />
        )}
      </FormGroup>
    </>
  )
}

function CredentialRow({
  autonomy,
  credential,
  onRemove,
}: {
  autonomy: Autonomy
  credential: Credential
  onRemove: () => void
}) {
  const [draft, setDraft] = useState<TokenDraft | null>(null)
  const { busy, error, store } = useStoreToken(autonomy)
  const repos = allowedRepos(credential)
  const isGit = credential.kind === 'git'
  const app = isGit ? githubAppOf(credential) : null
  const mine = !!credential.updated_by && credential.updated_by === autonomy.facts.data?.ownerUserId
  const replace = () =>
    draft &&
    void store(
      credential.ref,
      draft,
      {
        emptyRepos: 'Keep at least one repository.',
        fallback: 'Could not replace the credential — try again.',
        done: 'Credential replaced',
      },
      app ?? undefined,
    ).then((ok) => (ok ? setDraft(null) : setDraft({ ...draft, value: '' })))
  return (
    <BuilderItem
      title={`${credential.label || credential.ref} · ${app ? 'GitHub App' : isGit ? 'Git host' : 'MCP source'}`}
      actions={
        <span className="tw:flex tw:gap-2">
          <Button
            variant="secondary"
            size="small"
            onClick={() => setDraft(draft ? null : blankDraft(repos))}
          >
            {draft ? 'Cancel' : 'Replace'}
          </Button>
          <Button variant="danger" size="small" onClick={onRemove}>
            Remove
          </Button>
        </span>
      }
    >
      {app && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          App {app.app_id} · installation {app.installation_id}
        </p>
      )}
      {isGit && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Repositories: {repos.join(' ')}
        </p>
      )}
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Updated {formatTimestamp(credential.updated_at ?? credential.created_at)}
        {mine ? ' by you' : ''}
      </p>
      {draft && (
        <>
          <TokenFields
            draft={draft}
            onChange={setDraft}
            valueLabel={
              app
                ? 'New private key file (.pem) — replaces the stored one'
                : 'New value — replaces the stored one'
            }
            reposLabel="Allowed repositories — owner/repo or owner/*"
            disabled={busy}
            keyFile={!!app}
          />
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {app
              ? 'Changing the repositories needs the private key file again — the stored one is never read back. The App and its installation stay the same.'
              : 'Changing the repositories needs the token again — the stored one is never read back.'}
          </p>
          {error && (
            <Note tone="danger" role="alert">
              {error}
            </Note>
          )}
          <span>
            <Button variant="primary" size="small" disabled={busy} onClick={replace}>
              {busy ? 'Replacing…' : app ? 'Replace key' : 'Replace token'}
            </Button>
          </span>
        </>
      )}
    </BuilderItem>
  )
}

function AddToken({ autonomy, held }: { autonomy: Autonomy; held: boolean }) {
  const hostId = useId()
  const [draft, setDraft] = useState<TokenDraft>(blankDraft)
  const { busy, error, store } = useStoreToken(autonomy)
  const save = () =>
    void store(GIT_HOST, draft, {
      emptyRepos: 'Add at least one repository the token may be used for.',
      fallback: 'Could not store the credential — try again.',
      done: 'Credential stored',
    }).then((ok) => setDraft(ok ? blankDraft() : { ...draft, value: '' }))
  return (
    <BuilderItem title="Add a git token">
      <FormGroup>
        <Label id={hostId}>Host</Label>
        <Select
          aria-labelledby={hostId}
          items={[{ value: GIT_HOST, label: GIT_HOST }]}
          value={GIT_HOST}
          onValueChange={() => undefined}
        />
      </FormGroup>
      {held && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          This agent already holds a github.com token — use Replace above to change it.
        </p>
      )}
      <TokenFields
        draft={draft}
        onChange={setDraft}
        valueLabel="Token — write-only"
        valuePlaceholder="A fine-grained token for these repositories"
        reposLabel="Allowed repositories — owner/repo or owner/*; at least one"
        disabled={busy}
      />
      {error && (
        <Note tone="danger" role="alert">
          {error}
        </Note>
      )}
      <span>
        <Button variant="primary" disabled={busy} onClick={save}>
          {busy ? 'Saving…' : 'Store token'}
        </Button>
      </span>
    </BuilderItem>
  )
}

export function credentialsSummary(rows: readonly Credential[] | undefined): string {
  if (!rows) return '…'
  const held = rows.filter((row) => row.kind === 'git').length
  return held ? `${held} held` : 'None'
}

export function GitAccessSection({
  chrome,
  autonomy,
}: {
  chrome: SectionChrome
  autonomy: Autonomy
}) {
  const queryClient = useQueryClient()
  const id = autonomy.target?.id ?? ''
  const rows = autonomy.credentials.data
  const failure = autonomy.credentials.error ? loadFailure(autonomy.credentials.error) : null
  const [removing, setRemoving] = useState<Credential | null>(null)
  const [busy, setBusy] = useState(false)
  const git = rows?.filter((row) => row.kind === 'git') ?? []
  const remove = () => {
    if (!removing) return
    setBusy(true)
    autonomy.client
      .removeCredential(id, removing.kind, removing.ref)
      .then(() =>
        queryClient.setQueryData<Credential[]>(autonomyKey(id, 'credentials'), (list) =>
          list?.filter((row) => credentialKey(row) !== credentialKey(removing)),
        ),
      )
      .catch((failure: unknown) =>
        toast.error(`Could not remove the credential: ${mutationError(failure, 'try again')}`),
      )
      .finally(() => {
        setBusy(false)
        setRemoving(null)
      })
  }
  return (
    <BuilderSection
      {...chrome}
      title="Git access"
      note="which repositories it may clone and push"
      summary={failure ? loadFailureSummary(failure) : credentialsSummary(rows)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        A GitHub token the agent clones and pushes with, limited to the repositories you list.
        Without one it has no git access at all. A token is stored the moment you add it.
      </p>
      {failure ? (
        <SectionLoadFailure kind={failure} what="Credentials" />
      ) : !rows ? (
        <StateView state="loading" message="Loading credentials…" />
      ) : (
        <>
          {git.length ? (
            git.map((credential) => (
              <CredentialRow
                key={credentialKey(credential)}
                autonomy={autonomy}
                credential={credential}
                onRemove={() => setRemoving(credential)}
              />
            ))
          ) : (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              No token — this agent cannot reach any repository.
            </p>
          )}
          <AddToken
            autonomy={autonomy}
            held={rows.some((row) => credentialKey(row) === `git:${GIT_HOST}`)}
          />
          <Note tone="neutral">
            Values are write-only: stored encrypted, never shown again, not even to you. Remove it
            and the agent loses access to those repositories.
          </Note>
        </>
      )}
      <ConfirmAction
        open={!!removing}
        title={`Remove the token for “${removing?.label || removing?.ref || ''}”?`}
        body="The stored token is deleted. From the next run the agent cannot clone or push these repositories."
        confirmLabel="Remove token"
        busy={busy}
        onCancel={() => setRemoving(null)}
        onConfirm={remove}
      />
    </BuilderSection>
  )
}
