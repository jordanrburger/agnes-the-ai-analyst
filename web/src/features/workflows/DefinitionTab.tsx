import { Button } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  CodeBlock,
  IndexBody,
  ListSearch,
  LoadFailed,
  StateView,
  StatusMark,
  Timestamp,
  type Column,
} from '../../patterns'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { DefinitionEditor, type EditStart } from './DefinitionEditor'
import { VERSION_KEY } from './keys'
import { ReadinessTab } from './ReadinessTab'
import { SavedVersionNote } from './SavedVersionNote'
import type { WorkflowShow, WorkflowVersion } from './types'
import { useVersionTest } from './useVersionTest'
import { useDesignerVersion } from './WorkflowDesigner'
import { useUrlSearchTerm } from '../../patterns/listState'
import { workflowError } from './errors'

function versionLabel(version: WorkflowVersion, active: number | null | undefined): string {
  return `Version ${version.version_number}${version.version_number === active ? ' (active)' : ''}`
}

function truncated(text: string): string {
  const chars = Array.from(text)
  return chars.length > 60 ? `${chars.slice(0, 60).join('')}…` : text
}

export function useVersionYaml(api: ApiClient, show: WorkflowShow, version: number | null) {
  const client = useMemo(() => workflowsApi(api), [api])
  const latest = show.version
  const cached = version !== null && latest?.version_number === version ? latest.yaml : undefined
  const query = useQuery({
    queryKey: VERSION_KEY(show.artifact_id, version),
    queryFn: async () => (await client.show(show.artifact_id, version)).version?.yaml ?? '',
    enabled: version !== null && cached === undefined,
  })
  return {
    yaml: cached ?? query.data,
    pending: cached === undefined && query.isPending && version !== null,
    error: query.error,
    refetch: query.refetch,
  }
}

export function DefinitionTab({
  api,
  show,
  onActivate,
  blockedReason,
  canEdit = false,
  readiness = false,
  isOwner = false,
  initialVersion = null,
}: {
  api: ApiClient
  show: WorkflowShow
  onActivate?: (version: number) => void
  blockedReason?: (version: number) => string | undefined
  canEdit?: boolean
  readiness?: boolean
  isOwner?: boolean
  initialVersion?: number | null
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const [editing, setEditing] = useState<EditStart | null>(null)
  const [saved, setSaved] = useState<number | null>(null)
  const latestNumber = show.version?.version_number ?? null
  const [picked, setPicked] = useState<number | null>(initialVersion)
  const [compare, setCompare] = useState<number | null>(null)
  const [extra, setExtra] = useState<WorkflowVersion[]>([])
  const [next, setNext] = useState<number | null | undefined>(undefined)
  const generation = useRef(0)
  useEffect(() => {
    generation.current += 1
    setExtra([])
    setNext(undefined)
  }, [show.active_activation_id])
  const nextBefore = next === undefined ? (show.versions_next_before ?? null) : next
  const more = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: async () => {
      const requestedFor = generation.current
      return { page: await client.show(show.artifact_id, null, nextBefore), requestedFor }
    },
    onSuccess: ({ page, requestedFor }) => {
      if (requestedFor !== generation.current) return
      setExtra((current) => [...current, ...page.versions])
      setNext(page.versions_next_before ?? null)
    },
  })
  const versions = useMemo(() => {
    const seen = new Set<number>()
    return [...show.versions, ...extra].filter((v) => {
      if (seen.has(v.version_number)) return false
      seen.add(v.version_number)
      return true
    })
  }, [show.versions, extra])
  const { term: typed, setTerm } = useUrlSearchTerm('versions_q', {
    count: nextBefore === null ? versions.length : undefined,
  })
  const term = typed.trim()
  useEffect(() => {
    if (term !== '' && nextBefore !== null && !more.isPending && !more.isError) more.mutate()
  }, [term, nextBefore, more])
  const shown = picked ?? latestNumber
  useDesignerVersion(shown)
  const versionTest = useVersionTest(client, show)
  const current = useVersionYaml(api, show, shown)
  const base = useVersionYaml(api, show, compare)

  if (latestNumber === null) {
    return <StateView state="empty" message="This workflow has no saved version yet." />
  }

  const columns: Column<WorkflowVersion>[] = [
    { id: 'version', header: 'Version', cell: (v) => versionLabel(v, show.active_version) },
    { id: 'saved', header: 'Saved', cell: (v) => <Timestamp value={v.created_at} /> },
    {
      id: 'note',
      header: 'Latest activation note',
      cell: (v) =>
        v.last_activation ? (
          <span title={v.last_activation.note ?? undefined}>
            {v.last_activation.note ? truncated(v.last_activation.note) : '—'}{' '}
            <Timestamp value={v.last_activation.activated_at} />
          </span>
        ) : (
          '—'
        ),
    },
  ]
  if (versions.some((v) => v.contract_drift.length > 0))
    columns.push({
      id: 'drift',
      header: 'Actions it uses',
      cell: (v) =>
        v.contract_drift.length > 0 ? (
          <StatusMark tone="needs-you" label="An action changed since" />
        ) : (
          'Unchanged'
        ),
    })
  const diffing = compare !== null && compare !== shown
  const older = diffing ? Math.min(compare, shown as number) : null
  const newer = diffing ? Math.max(compare, shown as number) : null
  const olderYaml = compare !== null && compare === older ? base.yaml : current.yaml
  const newerYaml = compare !== null && compare === older ? current.yaml : base.yaml
  const filtered = versions.filter((v) =>
    matchesAllTerms(
      [`version ${v.version_number}`, v.version_number === show.active_version ? 'active' : ''],
      term,
    ),
  )
  const filterable =
    versions.length > QUICK_FILTER_THRESHOLD ||
    nextBefore !== null ||
    (typed !== '' && versions.length > 0)
  const startEditing = () => {
    if (shown === null || current.yaml === undefined) return
    setSaved(null)
    setEditing({ from: shown, yaml: current.yaml, head: latestNumber })
  }
  const savedNote =
    saved !== null ? (
      <SavedVersionNote
        show={show}
        version={saved}
        canActivate={onActivate !== undefined}
        onActivate={onActivate}
        blockedReason={blockedReason}
        onDismiss={() => setSaved(null)}
      />
    ) : null

  if (editing) {
    return (
      <DefinitionEditor
        api={api}
        show={show}
        start={editing}
        canActivate={onActivate !== undefined}
        onCancel={() => setEditing(null)}
        onSaved={(version) => {
          setEditing(null)
          setCompare(null)
          setPicked(version)
          setSaved(version)
        }}
      />
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {savedNote}
      {readiness && (
        <ReadinessTab api={api} show={show} versionOverride={shown} isOwner={isOwner} />
      )}
      <SectionCard id="workflow-versions" title="Versions" meta={`${versions.length} saved`}>
        {filterable && (
          <ListSearch
            count={versions.length}
            noun={{ one: 'version', other: 'versions' }}
            placeholder="Find a version"
            value={typed}
            onChange={setTerm}
          />
        )}
        <IndexBody
          columns={columns}
          rows={filtered}
          rowKey={(v) => String(v.version_number)}
          state={
            term !== '' && versions.length > 0 && filtered.length === 0 ? 'nothing_found' : 'ready'
          }
          selectedKey={shown === null ? null : String(shown)}
          onRowActivate={(v) => setPicked(v.version_number)}
          rowActions={{
            label: (v) => `Actions for version ${v.version_number}`,
            menu: (v) => [
              { label: 'Show this version', onSelect: () => setPicked(v.version_number) },
              {
                label: `Compare with version ${shown}`,
                disabled: v.version_number === shown,
                disabledReason: 'This is the version shown.',
                onSelect: () => setCompare(v.version_number),
              },
              ...(show.can_test_versions
                ? [
                    {
                      label: 'Test this version',
                      disabled: versionTest.isPending || v.test_refusal != null,
                      disabledReason: v.test_refusal ?? 'A test run is starting.',
                      onSelect: () => versionTest.mutate(v.version_number),
                    },
                  ]
                : []),
              ...(onActivate
                ? [
                    {
                      label: 'Activate this version',
                      disabled: blockedReason?.(v.version_number) !== undefined,
                      disabledReason: blockedReason?.(v.version_number),
                      onSelect: () => onActivate(v.version_number),
                    },
                  ]
                : []),
            ],
          }}
          messages={{
            loading: null,
            empty: 'No versions yet.',
            nothingFound: 'No version matches.',
          }}
          footer={
            nextBefore !== null ? (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={more.isPending}
                onClick={() => more.mutate()}
              >
                {more.isPending
                  ? 'Loading…'
                  : more.isError
                    ? 'Try loading older versions again'
                    : 'Show older versions'}
              </Button>
            ) : undefined
          }
        />
      </SectionCard>
      <SectionCard
        id="workflow-definition"
        title={diffing ? `Version ${older} to version ${newer}` : `Version ${shown}`}
        description={
          diffing
            ? 'Lines marked + were added and lines marked - were removed going from the older version to the newer one.'
            : 'The definition as saved, in YAML.'
        }
        actions={
          diffing ? (
            <Button type="button" variant="invisible" size="small" onClick={() => setCompare(null)}>
              Stop comparing
            </Button>
          ) : canEdit ? (
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabledReason={
                current.yaml === undefined ? 'The definition is still loading.' : undefined
              }
              onClick={startEditing}
            >
              Edit
            </Button>
          ) : undefined
        }
      >
        {current.pending || (diffing && base.pending) ? (
          <StateView state="loading" message="Loading the definition…" />
        ) : current.error || base.error ? (
          <LoadFailed
            what="the definition"
            query={current.error ? current : base}
            reason={workflowError((current.error ? current : base).error)}
          />
        ) : (
          <CodeBlock
            code={(diffing ? newerYaml : current.yaml) ?? ''}
            label={diffing ? 'Changes between two versions' : `Definition of version ${shown}`}
            compareTo={diffing ? (olderYaml ?? '') : undefined}
          />
        )}
      </SectionCard>
    </div>
  )
}
