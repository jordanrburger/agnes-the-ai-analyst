import { AppLink } from '../../patterns/AppLink'
import { StatusMark } from '../../patterns/StatusMark'
import { Button, Combobox, FormGroup, Label } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  ConfirmAction,
  FactList,
  IndexSection,
  ResultDialog,
  RowActions,
  LoadFailed,
  StateView,
  Timestamp,
  type Column,
  type Fact,
} from '../../patterns'
import {
  failureMessage,
  type AgentBinding,
  type PromptsData,
  type Repository,
  type RepositoryApi,
  type RepositoryBody,
  type RepositorySync,
} from './api'
import { DialogShell } from '../../patterns/DialogShell'
import { SectionCard } from '../../patterns/SectionCard'
import { RepositoryDialog } from './RepositoryDialog'
import { useUrlSearchTerm } from '../../patterns/listState'

const REPO_KEY = ['admin-prompts', 'repository'] as const
const AGENTS_KEY = ['admin-prompts', 'agent-bindings'] as const
const ZIP_URL = '/api/initial-workspace.zip'

export interface RepositoryTabProps {
  client: RepositoryApi
  data: PromptsData
  toast: (message: string, tone: 'success' | 'error') => void
  changed: () => Promise<void>
}

type Confirm = { kind: 'delete' } | { kind: 'unbind'; agent: AgentBinding }

function scheduleText(repo: Repository): string {
  if (repo.sync_schedule === '') return 'Disabled'
  return repo.sync_schedule || `${repo.sync_schedule_default} (default)`
}

const BINDABLE = [
  { kind: 'install', title: 'Install prompt' },
  { kind: 'workspace', title: 'Workspace prompt' },
] as const

const AGENT_COLUMNS: Column<AgentBinding>[] = [
  { id: 'name', header: 'Agent', cell: (a) => a.name || a.slug },
  { id: 'owner', header: 'Owner', cell: (a) => a.owner_email ?? '' },
  {
    id: 'binding',
    header: 'Prompt file',
    cell: (a) =>
      a.git_path ? (
        <span className="tw:flex tw:items-center tw:gap-2">
          <code>{a.git_path}</code>
          {a.drifted && <StatusMark tone="needs-you" label="Drifted" />}
          {!a.resolvable && <StatusMark tone="failed" label="Missing" />}
        </span>
      ) : (
        'Not bound'
      ),
  },
]

export function RepositoryTab({ client, data, toast, changed }: RepositoryTabProps) {
  const queryClient = useQueryClient()
  const repository = useQuery({ queryKey: REPO_KEY, queryFn: client.load })
  const agents = useQuery({ queryKey: AGENTS_KEY, queryFn: client.agents, retry: false })
  const [editing, setEditing] = useState(false)
  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [binding, setBinding] = useState<AgentBinding | null>(null)
  const [bindPath, setBindPath] = useState<string | null>(null)
  const [synced, setSynced] = useState<RepositorySync | null>(null)
  const [busy, setBusy] = useState(false)
  const { term: search, setTerm: setSearch } = useUrlSearchTerm()

  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: REPO_KEY }),
      queryClient.invalidateQueries({ queryKey: AGENTS_KEY }),
      changed(),
    ])
  }

  const run = async (work: () => Promise<string | void>) => {
    setBusy(true)
    try {
      const message = await work()
      if (message) toast(message, 'success')
    } catch (error) {
      toast(failureMessage(error), 'error')
    } finally {
      await refresh().catch(() => undefined)
      setBusy(false)
    }
  }

  const save = (body: RepositoryBody) =>
    run(async () => {
      await client.save(body)
      setEditing(false)
      return 'Template repository saved'
    })

  const sync = () =>
    run(async () => {
      setSynced(await client.sync())
    })

  const confirmed = () =>
    run(async () => {
      if (!confirm) return
      if (confirm.kind === 'delete') {
        await client.remove()
        setConfirm(null)
        return 'Template repository removed'
      }
      await client.unbindAgent(confirm.agent.agent_id)
      setConfirm(null)
      return `${confirm.agent.name || confirm.agent.slug} no longer follows a prompt file`
    })

  const bind = () =>
    run(async () => {
      if (!binding || !chosenFile) return
      await client.bindAgent(binding.agent_id, chosenFile)
      const name = binding.name || binding.slug
      setBinding(null)
      return `${name} now follows ${chosenFile}`
    })

  const openBind = (agent: AgentBinding) => {
    const suggested = `agents/${agent.slug}.md`
    setBindPath(agent.git_path ?? (data.files.files.includes(suggested) ? suggested : null))
    setBinding(agent)
  }

  const repo = repository.data
  const configured = Boolean(repo?.configured)
  const files = [...data.files.files].sort((a, b) => {
    const agentsFirst = Number(!a.startsWith('agents/')) - Number(!b.startsWith('agents/'))
    return agentsFirst || a.localeCompare(b)
  })
  const chosenFile = bindPath && files.includes(bindPath) ? bindPath : null

  const repoFacts: Fact[] = repo
    ? [
        { label: 'URL', value: repo.url ?? '' },
        { label: 'Branch', value: repo.branch || 'Default branch' },
        { label: 'Auto-sync', value: scheduleText(repo) },
        { label: 'Last synced', value: <Timestamp value={repo.last_synced_at} empty="Never" /> },
        {
          label: 'Last commit',
          value: repo.last_commit_sha ? <code>{repo.last_commit_sha.slice(0, 12)}</code> : 'None',
        },
        { label: 'Files', value: String(repo.file_count) },
        { label: 'Access token', value: repo.has_token ? 'Stored' : 'None' },
        ...(repo.last_error
          ? [{ label: 'Last error', value: repo.last_error, tone: 'warn' as const }]
          : []),
      ]
    : []

  const bindingFacts: Fact[] = BINDABLE.map(({ kind, title }) => {
    const prompt = data.prompts[kind]
    return {
      label: title,
      value:
        prompt?.source_mode === 'git' && prompt.git_path ? (
          <code>{prompt.git_path}</code>
        ) : (
          'Not bound (Editor or default)'
        ),
    }
  })

  const agentsBlocked = agents.error instanceof ApiError && agents.error.status === 501

  return (
    <>
      <SectionCard
        id="repository"
        title="Repository"
        actions={
          configured ? (
            <>
              <Button size="small" onClick={sync} disabled={busy}>
                {busy && synced === null ? 'Syncing…' : 'Sync now'}
              </Button>
              {repo?.last_commit_sha ? (
                <Button asChild variant="secondary" size="small">
                  <AppLink href={ZIP_URL} download>
                    Download zip
                  </AppLink>
                </Button>
              ) : (
                <Button
                  variant="secondary"
                  size="small"
                  disabledReason="Sync the repository first; there is no commit to download yet."
                >
                  Download zip
                </Button>
              )}
              <Button
                variant="secondary"
                size="small"
                onClick={() => setEditing(true)}
                disabled={busy}
              >
                Edit
              </Button>
              <Button
                variant="danger"
                size="small"
                onClick={() => setConfirm({ kind: 'delete' })}
                disabled={busy}
              >
                Delete
              </Button>
            </>
          ) : (
            repository.isSuccess && (
              <Button size="small" onClick={() => setEditing(true)}>
                Link repository
              </Button>
            )
          )
        }
      >
        {repository.isPending ? (
          <StateView state="loading" message="Loading the template repository…" />
        ) : repository.isError ? (
          <LoadFailed what="the template repository" query={repository} />
        ) : configured ? (
          <FactList facts={repoFacts} />
        ) : (
          <StateView
            state="empty"
            message="No template repository is linked. Link one to seed every analyst workspace from Git."
          />
        )}
      </SectionCard>
      <SectionCard id="prompt-bindings" title="Prompt bindings">
        <FactList facts={bindingFacts} />
      </SectionCard>
      {agentsBlocked ? (
        <SectionCard id="agent-prompts" title="Agent prompts">
          <StateView
            state="blocked"
            message="Agent prompt binding requires the Postgres app-state backend."
          />
        </SectionCard>
      ) : (
        <IndexSection<AgentBinding>
          title="Agent prompts"
          query={agents}
          search={{
            label: 'Filter agents',
            placeholder: 'Filter by agent or owner…',
            value: search,
            onChange: setSearch,
            searchText: (a) => [a.name, a.slug, a.owner_email ?? '', a.git_path ?? ''],
          }}
          count={{ noun: 'agent' }}
          empty={<StateView state="empty" message="No agents on this instance yet." />}
          body={{
            columns: AGENT_COLUMNS,
            rowKey: (a) => a.agent_id,
            rowActions: (a) => (
              <RowActions
                actions={[
                  {
                    label: a.git_path ? 'Change file' : 'Bind',
                    disabled: !configured || busy,
                    disabledReason: configured ? undefined : 'Link a template repository first.',
                    onClick: () => openBind(a),
                  },
                  ...(a.git_path
                    ? [
                        {
                          label: 'Unbind',
                          tone: 'danger' as const,
                          disabled: busy,
                          onClick: () => setConfirm({ kind: 'unbind', agent: a }),
                        },
                      ]
                    : []),
                ]}
              />
            ),
            messages: {
              loading: 'Loading agents',
              empty: 'No agents on this instance yet.',
              failed: 'Failed to load agents',
            },
          }}
        />
      )}
      <RepositoryDialog
        open={editing}
        current={repo ?? null}
        busy={busy}
        onCancel={() => setEditing(false)}
        onSave={save}
      />
      <ConfirmAction
        open={confirm !== null}
        title={confirm?.kind === 'unbind' ? 'Unbind agent prompt?' : 'Delete template repository?'}
        body={
          confirm?.kind === 'unbind'
            ? `${confirm.agent.name || confirm.agent.slug} keeps its current prompt text and stops following ${confirm.agent.git_path}.`
            : 'Removes the link and the cloned files. New analyst workspaces fall back to the default template, and prompts bound to Git fall back to their defaults.'
        }
        confirmLabel={confirm?.kind === 'unbind' ? 'Unbind' : 'Delete'}
        busyLabel={confirm?.kind === 'unbind' ? 'Unbinding…' : 'Deleting…'}
        busy={busy}
        tone="danger"
        onCancel={() => setConfirm(null)}
        onConfirm={confirmed}
      />
      <DialogShell
        open={binding !== null}
        title={`Bind ${binding?.name || binding?.slug || 'agent'} to a prompt file`}
        onDismiss={() => setBinding(null)}
        actions={
          <>
            <Button variant="invisible" onClick={() => setBinding(null)} disabled={busy}>
              Cancel
            </Button>
            <Button
              onClick={bind}
              disabled={busy}
              disabledReason={chosenFile ? undefined : 'Pick a file to bind.'}
            >
              {busy ? 'Binding…' : 'Bind'}
            </Button>
          </>
        }
      >
        <FormGroup>
          <Label htmlFor="agent-prompt-file">Prompt file</Label>
          <Combobox<string>
            id="agent-prompt-file"
            placeholder="Search files in the template repository"
            items={files}
            value={chosenFile}
            onValueChange={(value) => setBindPath(value)}
            itemToStringLabel={(file) => file}
          />
          <FormGroup.Help>
            The agent's system prompt follows this file on every sync.
          </FormGroup.Help>
        </FormGroup>
      </DialogShell>
      {synced && (
        <ResultDialog
          title={
            synced.render_dry_run.ok
              ? 'Template repository synced'
              : 'Template repository synced with errors'
          }
          onClose={() => setSynced(null)}
        >
          <FactList
            facts={[
              { label: 'Result', value: synced.action },
              {
                label: 'Commit',
                value: synced.commit_sha ? <code>{synced.commit_sha.slice(0, 12)}</code> : 'None',
              },
              { label: 'Files', value: String(synced.file_count) },
              { label: 'Synced at', value: <Timestamp value={synced.synced_at} empty="Never" /> },
              {
                label: 'Template check',
                value: synced.render_dry_run.ok ? (
                  'Passed'
                ) : (
                  <ul>
                    {synced.render_dry_run.errors.map((error) => (
                      <li key={error}>{error}</li>
                    ))}
                  </ul>
                ),
              },
            ]}
          />
        </ResultDialog>
      )}
    </>
  )
}
