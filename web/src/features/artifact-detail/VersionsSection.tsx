import { Badge, Button } from '@keboola/design'
import { useState } from 'react'
import {
  IndexBody,
  LoadFailed,
  StatusMark,
  Timestamp,
  type Column,
  type FailedQuery,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { ArtifactVersion } from './api'
import { firstVersions, sortedVersions } from './model'

export interface VersionsSectionProps {
  versions: ArtifactVersion[] | undefined
  loading: boolean
  failed: FailedQuery | null
  head: number | null | undefined
  readers?: number | null
  canManage: boolean
  onCompare: (number: number) => void
  onMakeCurrent: (number: number) => void
  onDelete: (number: number) => void
}

export function VersionsSection({
  versions,
  loading,
  failed,
  head,
  readers,
  canManage,
  onCompare,
  onMakeCurrent,
  onDelete,
}: VersionsSectionProps) {
  const [all, setAll] = useState(false)
  if (loading) return <StateView state="loading" message="Loading versions" />
  if (failed) return <LoadFailed what="the versions" query={failed} />
  const rows = all ? sortedVersions(versions ?? []) : firstVersions(versions ?? [], head)
  const total = versions?.length ?? 0
  const columns: Column<ArtifactVersion>[] = [
    {
      id: 'number',
      header: '#',
      cell: (v) => (
        <span className="tw:inline-flex tw:items-center tw:gap-2 tw:whitespace-nowrap">
          v{v.number}
          {v.number === head && (
            <Badge variant="pill" color="green-inverse">
              current version
            </Badge>
          )}
          {v.number === readers && (
            <Badge variant="pill" color="blue-inverse">
              readers see this version
            </Badge>
          )}
        </span>
      ),
    },
    { id: 'state', header: 'State', cell: () => <StatusMark tone="ready" label="Live" /> },
    {
      id: 'note',
      header: 'Note',
      cell: (v) => (
        <span className="tw:line-clamp-1" title={v.note ?? undefined}>
          {v.note || '—'}
        </span>
      ),
    },
    { id: 'base', header: 'Base', cell: (v) => (v.base_version ? `v${v.base_version}` : '—') },
    { id: 'created', header: 'Created', cell: (v) => <Timestamp value={v.reserved_at ?? null} /> },
  ]
  return (
    <IndexBody<ArtifactVersion>
      columns={columns}
      rows={rows}
      rowKey={(v) => String(v.number)}
      state="ready"
      tableClassName="ds-table"
      messages={{ loading: null, empty: 'No versions yet.' }}
      rowActions={{
        quick: (v) =>
          head && v.number !== head ? (
            <Button variant="secondary" size="small" onClick={() => onCompare(v.number)}>
              Compare with current version
            </Button>
          ) : null,
        menu: (v) =>
          canManage
            ? [
                ...(v.number !== head
                  ? [{ label: 'Make current version', onSelect: () => onMakeCurrent(v.number) }]
                  : []),
                { label: 'Delete', danger: true, onSelect: () => onDelete(v.number) },
              ]
            : [],
        label: (v) => `Actions for v${v.number}`,
      }}
      footer={
        !all && total > rows.length ? (
          <Button variant="invisible" size="small" onClick={() => setAll(true)}>
            Show all ({total})
          </Button>
        ) : null
      }
    />
  )
}
