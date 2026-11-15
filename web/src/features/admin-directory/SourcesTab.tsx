import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { IndexSection, StateView, type QueryLike } from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import { DirectorySettings } from './DirectorySettings'
import { REMOVED_META, removedColumns, type RemovedRow } from './removedSources'
import { moveSource } from './reviewApi'
import { sourceColumns, sourcesMeta, type SourceRow } from './sources'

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
  return (
    <>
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
                Add Workday, Personio or SCIM, or import a file from your HR system or workspace
                with <strong>Add a source</strong> or <code>agnes admin directory import</code>; it
                shows here with how many of its people have an account.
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
          rowKey: (row) => row.key,
          selectedKey: opened,
          onRowActivate: (row: SourceRow) => {
            if (row.hr) onOpen(row.key)
          },
          rowActions: {
            label: (row: SourceRow) => `Actions for ${row.name}`,
            menu: (row: SourceRow) => [
              ...(row.hr ? [{ label: 'Open', onSelect: () => onOpen(row.key) }] : []),
              ...(row.history ? [{ label: 'History', onSelect: () => onHistory(row.key) }] : []),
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
    </>
  )
}
