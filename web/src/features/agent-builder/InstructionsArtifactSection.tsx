import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { DebouncedSearchInput, Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import type { InstructionArtifact, MoreApi } from './moreApi'
import type { SectionChrome } from './SectionLoadFailure'
import { moreKey } from './useMoreWork'
import { VOICE_MESSAGES, instructionsSummary, voiceError } from './voiceModel'

export const instructionsHidden = (failure: unknown): boolean =>
  failure instanceof ApiError && (failure.status === 501 || failure.status === 404)

function Picker({
  client,
  busy,
  canCancel,
  onPick,
  onCancel,
}: {
  client: MoreApi
  busy: boolean
  canCancel: boolean
  onPick: (id: string) => void
  onCancel: () => void
}) {
  const [query, setQuery] = useState('')
  const results = useQuery({
    queryKey: ['agent-builder', 'artifact-search', query],
    queryFn: () => client.searchArtifacts(query.trim()),
    retry: false,
  })
  const failure =
    results.error instanceof ApiError &&
    (results.error.status === 404 || results.error.status === 403)
      ? VOICE_MESSAGES.artifacts_disabled
      : results.error
        ? voiceError(results.error)
        : ''
  return (
    <>
      <DebouncedSearchInput
        q={query}
        label="Find an artifact"
        placeholder="Search by title"
        onCommit={setQuery}
      />
      {failure ? (
        <Note tone="danger" role="alert">
          {failure}
        </Note>
      ) : results.isPending ? (
        <StateView state="loading" message="Searching…" />
      ) : !results.data?.length ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No artifact matches.</p>
      ) : (
        results.data.map((hit) => (
          <span key={hit.id} className="tw:flex tw:items-center tw:justify-between tw:gap-2">
            <span className="tw:text-sm">
              <strong>{hit.title || 'Untitled'}</strong>
              {(hit.owner_name || hit.owner_email) && (
                <span className="tw:block tw:text-muted-foreground">
                  {hit.owner_name || hit.owner_email}
                </span>
              )}
            </span>
            <Button variant="secondary" size="small" disabled={busy} onClick={() => onPick(hit.id)}>
              Use
            </Button>
          </span>
        ))
      )}
      {canCancel && (
        <span>
          <Button variant="invisible" size="small" onClick={onCancel}>
            Cancel
          </Button>
        </span>
      )}
    </>
  )
}

export function InstructionsArtifactSection({
  chrome,
  client,
  agentId,
}: {
  chrome: SectionChrome
  client: MoreApi
  agentId: string
}) {
  const queryClient = useQueryClient()
  const key = moreKey(agentId, 'instruction-artifact')
  const state = useQuery({
    queryKey: key,
    queryFn: () => client.instructionArtifact(agentId),
    retry: false,
  })
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (state.error && instructionsHidden(state.error)) return null
  const current: InstructionArtifact | null | undefined = state.isPending
    ? undefined
    : (state.data ?? null)

  const run = (work: () => Promise<void>) => {
    setBusy(true)
    setError('')
    work()
      .catch((failure: unknown) => setError(voiceError(failure)))
      .finally(() => setBusy(false))
  }
  const bind = (artifactId: string) =>
    run(async () => {
      queryClient.setQueryData(key, await client.bindArtifact(agentId, artifactId))
      setPicking(false)
    })
  const unbind = () =>
    run(async () => {
      await client.unbindArtifact(agentId)
      setPicking(false)
      await queryClient.invalidateQueries({ queryKey: key })
    })

  const body = () => {
    if (current === undefined) return <StateView state="loading" message="Loading instructions…" />
    if (current === null) return null
    if (current.source_mode === 'git')
      return <Note tone="neutral">{VOICE_MESSAGES.prompt_bound_to_git}</Note>
    if (current.artifact_id && !picking)
      return (
        <>
          <BuilderItem
            title={current.title || 'An artifact you cannot open'}
            actions={
              <span className="tw:flex tw:gap-2">
                <Button
                  variant="secondary"
                  size="small"
                  disabled={busy}
                  onClick={() => {
                    setPicking(true)
                    setError('')
                  }}
                >
                  Change
                </Button>
                <Button variant="danger" size="small" disabled={busy} onClick={unbind}>
                  Stop using it
                </Button>
              </span>
            }
          >
            {current.editors.length > 0 && (
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                Who can change how this agent behaves:{' '}
                {current.editors
                  .map((editor) => `${editor.name}${editor.kind === 'group' ? ' (group)' : ''}`)
                  .join(', ')}
              </p>
            )}
          </BuilderItem>
          {current.warning && <Note tone="warn">{current.warning}</Note>}
        </>
      )
    return (
      <Picker
        client={client}
        busy={busy}
        canCancel={!!current.artifact_id}
        onPick={bind}
        onCancel={() => {
          setPicking(false)
          setError('')
        }}
      />
    )
  }

  return (
    <BuilderSection
      {...chrome}
      title="Instructions from artifact"
      note="where its instructions come from"
      summary={instructionsSummary(current)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Let an artifact's current version be this agent's instructions, in chat and in calls.
      </p>
      <Note tone="neutral">
        Anyone who can edit the artifact changes how this agent behaves. Its current version is read
        at the start of every chat and call; the prompt in Identity is not used while an artifact is
        set.
      </Note>
      {body()}
      {(error || (state.error && voiceError(state.error))) && (
        <Note tone="danger" role="alert">
          {error || voiceError(state.error)}
        </Note>
      )}
    </BuilderSection>
  )
}
