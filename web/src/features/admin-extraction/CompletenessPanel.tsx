import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  IndexBody,
  IndexSection,
  Note,
  pluralize,
  SidePanel,
  SidePanelSection,
  StateView,
  Timestamp,
  type Column,
} from '../../patterns'
import { extractionApi } from './api'
import { fmtNum } from './format'
import type { CompletenessRow, FleetRow, ShardInfo, UncoveredFolder } from './types'
import { humanError } from '../../api/errorMessages'

const COMPLETENESS_COLUMNS: Column<CompletenessRow>[] = [
  { id: 'label', header: 'Scope', cell: (row) => <strong>{row.label}</strong> },
  { id: 'expected', header: 'Expected', cell: (row) => fmtNum(row.expected) },
  { id: 'indexed', header: 'Indexed', cell: (row) => fmtNum(row.indexed) },
  { id: 'rejected', header: 'Rejected', cell: (row) => fmtNum(row.rejected) },
  { id: 'failed', header: 'Failed', cell: (row) => fmtNum(row.failed) },
  { id: 'empty', header: 'Empty', cell: (row) => fmtNum(row.empty) },
  { id: 'unsupported', header: 'Unsupported', cell: (row) => fmtNum(row.skipped_unsupported) },
  { id: 'oversize', header: 'Oversize', cell: (row) => fmtNum(row.oversize) },
  { id: 'gap', header: 'Gap', cell: (row) => fmtNum(row.gap) },
  { id: 'status', header: 'Status', cell: (row) => row.status },
]

const UNCOVERED_COLUMNS: Column<UncoveredFolder>[] = [
  { id: 'path', header: 'Folder', cell: (row) => <strong>{row.path}</strong> },
  { id: 'siblings', header: 'Scoped siblings', cell: (row) => fmtNum(row.scoped_siblings) },
  { id: 'nested', header: 'Scopes inside', cell: (row) => fmtNum(row.nested_scopes) },
]

const SHARD_COLUMNS: Column<ShardInfo>[] = [
  { id: 'label', header: 'Shard', cell: (row) => row.label || `#${row.index ?? ''}` },
  { id: 'outcome', header: 'Outcome', cell: (row) => row.outcome || '—' },
  {
    id: 'files',
    header: 'Files',
    cell: (row) =>
      `${fmtNum(row.files_done)} / ${fmtNum(row.files_seen)}` +
      (row.expected != null ? ` of ${fmtNum(row.expected)}` : ''),
  },
  {
    id: 'checkpoint',
    header: 'Checkpoint',
    cell: (row) => (
      <>
        <Timestamp value={row.checkpoint_at} />
        {row.stuck ? ' · stuck?' : ''}
      </>
    ),
  },
  { id: 'error', header: 'Error', cell: (row) => row.error || '—' },
]

interface Props {
  api: ApiClient
  row: FleetRow | null
  onClose: () => void
}

export function CompletenessPanel({ api, row, onClose }: Props) {
  const connectionId = row?.connection_id ?? null
  const queryKey = ['admin-extraction', 'completeness', connectionId]
  const queryClient = useQueryClient()
  const [recounting, setRecounting] = useState(false)
  const [folderSearch, setFolderSearch] = useState('')
  const [searchedFor, setSearchedFor] = useState(connectionId)
  if (connectionId !== searchedFor) {
    setSearchedFor(connectionId)
    setFolderSearch('')
  }
  const query = useQuery({
    queryKey,
    queryFn: () => extractionApi(api).completeness(connectionId as string, false),
    enabled: connectionId !== null,
  })
  const recount = async () => {
    setRecounting(true)
    await queryClient
      .fetchQuery({
        queryKey,
        queryFn: () => extractionApi(api).completeness(connectionId as string, true),
        staleTime: 0,
      })
      .catch(() => undefined)
    setRecounting(false)
  }
  const data = query.data
  const shards = row?.run?.shards ?? []
  return (
    <SidePanel
      open={row !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title="Completeness"
      subtitle={row?.connection_name || row?.connection_id}
      size="wide"
      footer={
        connectionId !== null ? (
          <Button
            variant="secondary"
            disabled={recounting || query.isFetching}
            onClick={() => void recount()}
          >
            {recounting ? 'Recounting…' : 'Recount'}
          </Button>
        ) : null
      }
    >
      {query.isPending ? <StateView state="loading" message="Loading…" /> : null}
      {query.isError ? (
        <Note tone="warn">
          {query.error instanceof Error ? humanError(query.error) : 'Failed to load completeness.'}
        </Note>
      ) : null}
      {data ? (
        <>
          {data.provisional ? (
            <Note tone="neutral">
              Provisional: the crawl is still running, so the expected counts may still move.
            </Note>
          ) : null}
          {(data.caveats ?? []).map((caveat) => (
            <Note key={caveat} tone="neutral">
              {caveat}
            </Note>
          ))}
          <IndexBody
            rows={[...data.rows, data.total]}
            state="ready"
            columns={COMPLETENESS_COLUMNS}
            rowKey={(r) => r.label + (r === data.total ? ':total' : '')}
            messages={{ loading: 'Loading…', empty: 'Nothing to show.' }}
          />
          {data.uncovered_folders?.length ? (
            <SidePanelSection
              title={pluralize(data.uncovered_folders.length, 'uncovered folder')}
              description="These folders sit next to two or more confirmed folder scopes, but no scope covers them, so they are never crawled. Add the ones you want with Add folders on the source card."
            >
              <IndexSection
                title="Uncovered folders"
                headless
                query={{
                  data: data.uncovered_folders,
                  isPending: false,
                  isError: false,
                  error: null,
                }}
                search={{
                  label: 'Search folders',
                  value: folderSearch,
                  onChange: setFolderSearch,
                  searchText: (r) => r.path,
                }}
                body={{
                  columns: UNCOVERED_COLUMNS,
                  rowKey: (r) => `${r.drive_id}:${r.item_id}`,
                  messages: {
                    loading: 'Loading…',
                    empty: 'Nothing to show.',
                    nothingFound: `No folders match “${folderSearch}”`,
                  },
                }}
              />
            </SidePanelSection>
          ) : null}
        </>
      ) : null}
      {shards.length ? (
        <IndexBody
          rows={shards}
          state="ready"
          columns={SHARD_COLUMNS}
          rowKey={(r) => String(r.index ?? r.label)}
          messages={{ loading: 'Loading…', empty: 'Nothing to show.' }}
        />
      ) : null}
    </SidePanel>
  )
}
