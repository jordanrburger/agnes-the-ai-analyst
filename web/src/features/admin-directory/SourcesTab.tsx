import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { IndexSection, StateView, type QueryLike } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { useUrlSearchTerm } from '../../patterns/listState'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import { DirectorySettings } from './DirectorySettings'
import { REMOVED_META, removedColumns, type RemovedRow } from './removedSources'
import { moveSource } from './reviewApi'
import { HeldEmptyDialog } from './HeldEmptyDialog'
import { MainSourceDialog } from './MainSourceDialog'
import { MainSourcePicker } from './MainSourcePicker'
import { mainSourceKey, readMainSource } from './mainSource'
import { sourceColumns, sourceGroups, sourcesMeta, type SourceRow } from './sources'

export function SourcesTab({
  api,
  query,
  removed,
  peopleOn,
  opened,
  onOpen,
  onHistory,
  onRemove,
}: {
  api: ApiClient
  query: QueryLike<SourceRow[]>
  removed: QueryLike<RemovedRow[]>
  peopleOn: boolean
  opened: string | null
  onOpen: (source: string) => void
  onHistory: (source: string) => void
  onRemove: (row: SourceRow) => void
}) {
  const { term, setTerm } = useUrlSearchTerm()
  const removedSearch = useUrlSearchTerm('removed')
  const queryClient = useQueryClient()
  const [switching, setSwitching] = useState<{ source: string | null } | null>(null)
  const [holding, setHolding] = useState<SourceRow | null>(null)
  const main = useQuery({
    queryKey: mainSourceKey,
    queryFn: readMainSource,
    enabled: peopleOn,
    retry: false,
  })
  const move = useMutation({
    mutationFn: ({ row, position }: { row: SourceRow; position: number }) =>
      moveSource(row.key, position),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    },
    onError: (error) => toast.error(directoryFailure(error)),
  })
  const current = main.data?.source ?? null
  return (
    <>
      {peopleOn && main.data && (
        <SectionCard id="main-source" title="Main source">
          <MainSourcePicker
            eligible={main.data.eligible}
            current={current}
            onPick={(source) => setSwitching({ source })}
          />
        </SectionCard>
      )}
      <IndexSection
        anchorId="sources"
        title="Sources"
        meta={sourcesMeta(peopleOn)}
        query={query}
        toolbarLabel="Search sources"
        search={{
          label: 'Search sources',
          placeholder: 'Search sources…',
          value: term,
          onChange: setTerm,
          searchText: (row) => [row.name, row.what],
        }}
        count={{ noun: 'source' }}
        empty={
          <StateView
            state="empty"
            size="page"
            title="No directory source yet"
            message={
              <>
                Add a SCIM source, or import a file from your HR system or workspace with{' '}
                <strong>Add a source</strong> or <code>agnes admin directory import</code>; it shows
                here with how many of its people have an account.
              </>
            }
          />
        }
        nothingFound="No sources match this search."
        body={{
          columns: sourceColumns(
            undefined,
            (row, position) => move.mutate({ row, position }),
            move.isPending,
          ),
          groups: sourceGroups,
          rowKey: (row) => row.key,
          selectedKey: opened,
          onRowActivate: (row: SourceRow) => {
            if (row.scim) onOpen(row.key)
          },
          rowActions: {
            label: (row: SourceRow) => `Actions for ${row.name}`,
            menu: (row: SourceRow) => [
              ...(row.scim ? [{ label: 'Open', onSelect: () => onOpen(row.key) }] : []),
              ...(row.history ? [{ label: 'History', onSelect: () => onHistory(row.key) }] : []),
              ...(peopleOn && (row.kind === 'import' || row.kind === 'scim')
                ? [
                    row.main
                      ? {
                          label: 'Stop using as main source…',
                          onSelect: () => setSwitching({ source: null }),
                        }
                      : {
                          label: 'Make main source…',
                          onSelect: () => setSwitching({ source: row.key }),
                        },
                  ]
                : []),
              ...(peopleOn &&
              (row.kind === 'import' || row.kind === 'scim' || row.kind === 'sync') &&
              !row.connect
                ? [{ label: 'Fields held even when empty…', onSelect: () => setHolding(row) }]
                : []),
              ...(row.removable
                ? [{ label: 'Remove source', danger: true, onSelect: () => onRemove(row) }]
                : []),
            ],
          },
          messages: {
            loading: 'Loading sources…',
            empty: '',
            failed: 'The directory sources did not load. Reload the page to try again.',
          },
        }}
      />
      {(removed.data?.length ?? 0) > 0 && (
        <IndexSection
          anchorId="removed-sources"
          title="Removed sources"
          meta={REMOVED_META}
          query={removed}
          toolbarLabel="Search removed sources"
          search={{
            label: 'Search removed sources',
            placeholder: 'Search removed sources…',
            value: removedSearch.term,
            onChange: removedSearch.setTerm,
            searchText: (row: RemovedRow) => [row.name],
          }}
          count={{ noun: 'removed source' }}
          nothingFound="No removed sources match this search."
          body={{
            columns: removedColumns(),
            rowKey: (row: RemovedRow) => row.key,
            rowActions: {
              label: (row: RemovedRow) => `Actions for ${row.name}`,
              menu: (row: RemovedRow) => [{ label: 'History', onSelect: () => onHistory(row.key) }],
            },
            messages: {
              loading: 'Loading removed sources…',
              empty: '',
              failed: 'The removed sources did not load. Reload the page to try again.',
            },
          }}
        />
      )}
      <DirectorySettings api={api} />
      {switching && (
        <MainSourceDialog
          source={switching.source}
          current={current}
          onClose={() => setSwitching(null)}
        />
      )}
      {holding && (
        <HeldEmptyDialog
          source={holding.key}
          label={holding.name}
          held={holding.heldEmpty ?? []}
          onClose={() => setHolding(null)}
        />
      )}
    </>
  )
}
