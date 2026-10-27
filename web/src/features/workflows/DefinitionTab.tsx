import { Button, Select } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { CodeBlock, IndexBody, StateView, StatusMark, Timestamp, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { VERSION_KEY } from './keys'
import type { WorkflowShow, WorkflowVersion } from './types'

const NONE = 'none'

function versionLabel(version: WorkflowVersion, active: number | null | undefined): string {
  return `Version ${version.version_number}${version.version_number === active ? ' (active)' : ''}`
}

function useVersionYaml(api: ApiClient, show: WorkflowShow, version: number | null) {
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
  }
}

export function DefinitionTab({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const latestNumber = show.version?.version_number ?? null
  const [picked, setPicked] = useState<number | null>(null)
  const [compare, setCompare] = useState<number | null>(null)
  const [extra, setExtra] = useState<WorkflowVersion[]>([])
  const [next, setNext] = useState<number | null | undefined>(undefined)
  const nextBefore = next === undefined ? (show.versions_next_before ?? null) : next
  const more = useMutation({
    mutationFn: () => client.show(show.artifact_id, null, nextBefore),
    onSuccess: (page) => {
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
  const shown = picked ?? latestNumber
  const current = useVersionYaml(api, show, shown)
  const base = useVersionYaml(api, show, compare)

  if (latestNumber === null) {
    return <StateView state="empty" message="This workflow has no saved version yet." />
  }

  const items = versions.map((v) => ({
    value: String(v.version_number),
    label: versionLabel(v, show.active_version),
  }))
  const columns: Column<WorkflowVersion>[] = [
    { id: 'version', header: 'Version', cell: (v) => versionLabel(v, show.active_version) },
    { id: 'saved', header: 'Saved', cell: (v) => <Timestamp value={v.created_at} /> },
    {
      id: 'drift',
      header: 'Actions it uses',
      cell: (v) =>
        v.contract_drift.length > 0 ? (
          <StatusMark tone="needs-you" label="An action changed since" />
        ) : (
          'Unchanged'
        ),
    },
  ]
  const diffing = compare !== null && compare !== shown

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <SectionCard
        id="workflow-definition"
        title={diffing ? `Version ${compare} to version ${shown}` : `Version ${shown}`}
        description={
          diffing
            ? 'Lines marked + were added and lines marked - were removed going from the older version to the newer one.'
            : 'The definition as saved, in YAML.'
        }
        actions={
          <>
            <Select
              aria-label="Version to show"
              items={items}
              value={shown === null ? undefined : String(shown)}
              onValueChange={(value) => setPicked(value ? Number(value) : null)}
            />
            <Select
              aria-label="Compare with"
              items={[{ value: NONE, label: 'No comparison' }, ...items]}
              value={compare === null ? NONE : String(compare)}
              onValueChange={(value) => setCompare(!value || value === NONE ? null : Number(value))}
            />
          </>
        }
      >
        {current.pending || (diffing && base.pending) ? (
          <StateView state="loading" message="Loading the definition…" />
        ) : current.error || base.error ? (
          <StateView state="failed" message={workflowError(current.error ?? base.error)} />
        ) : (
          <CodeBlock
            code={current.yaml ?? ''}
            label={diffing ? 'Changes between two versions' : `Definition of version ${shown}`}
            compareTo={diffing ? (base.yaml ?? '') : undefined}
          />
        )}
      </SectionCard>
      <SectionCard id="workflow-versions" title="Versions" meta={`${versions.length} saved`}>
        <IndexBody
          columns={columns}
          rows={versions}
          rowKey={(v) => String(v.version_number)}
          state="ready"
          selectedKey={shown === null ? null : String(shown)}
          onRowActivate={(v) => setPicked(v.version_number)}
          messages={{ loading: null, empty: 'No versions yet.' }}
          footer={
            nextBefore !== null ? (
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={more.isPending}
                onClick={() => more.mutate()}
              >
                {more.isPending ? 'Loading…' : 'Show older versions'}
              </Button>
            ) : undefined
          }
        />
      </SectionCard>
    </div>
  )
}
