import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { TitleCell, ConfirmAction, IndexSection, Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi } from './api'
import { CollectionCuration } from './CollectionCuration'

export function CollectionSection({
  client,
  artifactId,
  enabled,
  canEdit,
  readerEnabled,
  readerUrl,
}: {
  client: ArtifactDetailApi
  artifactId: string
  enabled: boolean
  canEdit: boolean
  readerEnabled: boolean
  readerUrl: string | null | undefined
}) {
  const cache = useQueryClient()
  const [search, setSearch] = useState('')
  const [memberSearch, setMemberSearch] = useState('')
  const [parentSearch, setParentSearch] = useState('')
  const [removing, setRemoving] = useState<{ id: string; title: string } | null>(null)
  const members = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collection-members'],
    queryFn: () => client.collectionMembers(artifactId),
    enabled,
  })
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collections'],
    queryFn: () => client.collections(artifactId),
  })
  const candidates = useQuery({
    queryKey: ['artifact-detail', artifactId, 'collection-search', search],
    queryFn: () => client.searchArtifacts(search),
    enabled: enabled && canEdit,
  })
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
  }
  const change = useMutation({
    mutationFn: async (action: { kind: 'enable' | 'add' | 'remove'; id?: string }) => {
      if (action.kind === 'enable') await client.setCollection(artifactId, true)
      else if (action.kind === 'add' && action.id)
        await client.addCollectionMember(artifactId, action.id)
      else if (action.id) await client.removeCollectionMember(artifactId, action.id)
    },
    onSuccess: (_data, action) => {
      toast.success(
        action.kind === 'enable'
          ? 'Artifact Collection created'
          : action.kind === 'add'
            ? 'Artifact added'
            : 'Artifact removed from collection',
      )
      setRemoving(null)
      setSearch('')
      refresh()
    },
  })
  return (
    <>
      {change.error && <Note tone="danger">{change.error.message}</Note>}
      {!enabled && canEdit && (
        <Button
          variant="secondary"
          disabled={change.isPending}
          onClick={() => change.mutate({ kind: 'enable' })}
        >
          Use as a collection homepage
        </Button>
      )}
      {enabled && readerEnabled && canEdit && (
        <CollectionCuration
          client={client}
          artifactId={artifactId}
          readerUrl={readerUrl}
          members={members.data}
        />
      )}
      {enabled && (
        <IndexSection
          title="Artifacts in this collection"
          query={{ ...members, data: members.data?.data }}
          search={{
            label: 'Find an artifact',
            value: memberSearch,
            onChange: setMemberSearch,
            searchText: (row) => row.title,
          }}
          empty="No artifacts added yet. Editors can find and add an artifact below."
          body={{
            messages: {
              loading: 'Loading…',
              empty: 'No records yet.',
              failed: 'Could not load records.',
            },
            rowKey: (row) => row.id,
            columns: [
              {
                id: 'title',
                header: 'Artifact',
                cell: (row) => (
                  <TitleCell
                    href={
                      readerEnabled && row.url
                        ? row.url
                        : `/artifacts/${encodeURIComponent(row.id)}`
                    }
                    title={row.title}
                  />
                ),
              },
            ],
            rowActions: {
              menu: (row) =>
                canEdit
                  ? [
                      { label: 'Edit artifact', href: `/artifacts/${encodeURIComponent(row.id)}` },
                      {
                        label: 'Remove from collection',
                        danger: true,
                        onSelect: () => setRemoving(row),
                      },
                    ]
                  : [],
              label: (row) => `Actions for ${row.title}`,
            },
          }}
        />
      )}
      {members.data?.partial && (
        <Note tone="neutral">
          Some artifacts are unavailable to you. Collection membership does not change their access.
        </Note>
      )}
      {enabled && canEdit && (
        <IndexSection
          title="Add an artifact"
          query={{
            ...candidates,
            isPending: candidates.isPending,
            data: candidates.data?.filter((row) => row.id !== artifactId) ?? [],
          }}
          search={{
            label: 'Find an artifact to add',
            value: search,
            onChange: setSearch,
            server: true,
          }}
          empty="No other accessible artifacts to add yet."
          nothingFound="No matching artifact to add."
          body={{
            messages: {
              loading: 'Loading…',
              empty: 'No records yet.',
              failed: 'Could not load records.',
            },
            rowKey: (row) => row.id,
            columns: [{ id: 'title', header: 'Artifact', cell: (row) => row.title }],
            rowActions: {
              quick: (row) => (
                <Button
                  variant="secondary"
                  size="small"
                  disabled={
                    change.isPending || members.data?.data.some((member) => member.id === row.id)
                  }
                  onClick={() => change.mutate({ kind: 'add', id: row.id })}
                >
                  {members.data?.data.some((member) => member.id === row.id) ? 'Added' : 'Add'}
                </Button>
              ),
              label: (row) => `Add ${row.title}`,
            },
          }}
        />
      )}
      <IndexSection
        title="Appears in"
        query={{ ...parents, data: parents.data?.data }}
        search={{
          label: 'Find a collection',
          value: parentSearch,
          onChange: setParentSearch,
          searchText: (row) => row.title,
        }}
        empty="No accessible collections link to this artifact."
        body={{
          messages: {
            loading: 'Loading…',
            empty: 'No records yet.',
            failed: 'Could not load records.',
          },
          rowKey: (row) => row.id,
          columns: [
            {
              id: 'title',
              header: 'Collection',
              cell: (row) => (
                <TitleCell
                  href={
                    readerEnabled && row.url ? row.url : `/artifacts/${encodeURIComponent(row.id)}`
                  }
                  title={row.title}
                />
              ),
            },
          ],
        }}
      />
      {parents.data?.partial && (
        <Note tone="neutral">Some collections are unavailable to you.</Note>
      )}
      <ConfirmAction
        open={removing !== null}
        title="Remove from collection?"
        body={
          removing
            ? `${removing.title} will remain available at its existing location. Only its membership is removed.`
            : undefined
        }
        confirmLabel="Remove from collection"
        busy={change.isPending}
        error={change.error?.message}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && change.mutate({ kind: 'remove', id: removing.id })}
      />
    </>
  )
}
