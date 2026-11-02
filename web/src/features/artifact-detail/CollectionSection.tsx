import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { TitleCell, ConfirmAction, IndexSection, Note, ResourcePicker } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi } from './api'
import { CollectionCuration } from './CollectionCuration'
import { collectionManageHref, collectionReaderHref, memberCollectionPath } from './model'

export function CollectionSection({
  client,
  artifactId,
  enabled,
  canEdit,
  readerEnabled,
  readerUrl,
  collectionShareId,
  ancestorPath,
}: {
  client: ArtifactDetailApi
  artifactId: string
  enabled: boolean
  canEdit: boolean
  readerEnabled: boolean
  readerUrl: string | null | undefined
  collectionShareId?: string | null
  ancestorPath: string[]
}) {
  const path = memberCollectionPath(ancestorPath, readerEnabled ? collectionShareId : undefined)
  const parentShareId = readerEnabled ? collectionShareId : undefined
  const cache = useQueryClient()
  const [pickerOpen, setPickerOpen] = useState(false)
  const [membershipDirty, setMembershipDirty] = useState(false)
  const [membershipGeneration, setMembershipGeneration] = useState(0)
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
  const refresh = async () => {
    await cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
  }
  const change = useMutation({
    meta: { errorShownInline: true },
    mutationFn: async (action: { kind: 'enable' | 'remove'; id?: string }) => {
      if (membershipDirty)
        throw new Error('Save or discard your changes before changing membership.')
      if (action.kind === 'enable') await client.setCollection(artifactId, true)
      else if (action.id) await client.removeCollectionMember(artifactId, action.id)
    },
    onSuccess: async (_data, action) => {
      toast.success(
        action.kind === 'enable'
          ? 'Artifact Collection created'
          : 'Artifact removed from collection',
      )
      setRemoving(null)
      await refresh()
      setMembershipGeneration((value) => value + 1)
    },
  })
  const memberList = (
    <IndexSection
      title="Artifacts in this collection"
      query={{ ...members, data: members.data?.data }}
      search={{
        label: 'Find an artifact',
        value: memberSearch,
        onChange: setMemberSearch,
        searchText: (row) => row.title,
      }}
      empty="No artifacts added yet. Editors can use Add documents to link an artifact."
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
                    ? (collectionReaderHref(row.url, readerUrl, parentShareId, path) ??
                      collectionManageHref(row.id, parentShareId, path))
                    : collectionManageHref(row.id, parentShareId, path)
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
                  {
                    label: 'Edit artifact',
                    href: collectionManageHref(row.id, parentShareId, path),
                  },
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
  )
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
      {members.error && (
        <Note tone="danger" actions={[{ label: 'Retry', onClick: () => void members.refetch() }]}>
          Could not load collection members. Retry before changing membership.
        </Note>
      )}
      {enabled && canEdit && (
        <Button
          variant="secondary"
          disabled={change.isPending || members.isPending}
          disabledReason={
            membershipDirty
              ? 'Save or discard your changes to the collection first.'
              : members.error
                ? 'The documents in this collection could not be loaded.'
                : undefined
          }
          onClick={() => setPickerOpen(true)}
        >
          Add documents
        </Button>
      )}
      {enabled && readerEnabled && canEdit && (
        <CollectionCuration
          key={membershipGeneration}
          client={client}
          artifactId={artifactId}
          readerUrl={readerUrl}
          collectionShareId={parentShareId}
          memberPath={path}
          ancestorPath={ancestorPath}
          members={members.data}
          onRemove={setRemoving}
          onDirtyChange={setMembershipDirty}
          membershipBusy={change.isPending}
          errorFallback={memberList}
        />
      )}
      {enabled && !(readerEnabled && canEdit) && memberList}
      {members.data?.partial && (
        <Note tone="neutral">
          Some artifacts are unavailable to you. Collection membership does not change their access.
        </Note>
      )}
      {enabled && canEdit && pickerOpen && (
        <ResourcePicker
          open={pickerOpen}
          title="Add documents to collection"
          source={`artifact-collection-${artifactId}`}
          noun={{ one: 'document', other: 'documents' }}
          kinds={[
            {
              key: 'artifact',
              label: 'Artifacts',
              glyph: 'doc',
              search: (term, offset) => client.searchCollectionCandidates(term, offset),
            },
          ]}
          unavailable={(item) =>
            item.id === artifactId
              ? 'This is the collection homepage.'
              : members.data?.data.some((member) => member.id === item.id)
                ? 'Already in this collection.'
                : null
          }
          footer={
            <Note tone="neutral">
              Search all artifacts you can access. Adding a document does not change who can read
              it.
            </Note>
          }
          submitLabel={(count) => `Add ${count} ${count === 1 ? 'document' : 'documents'}`}
          onDismiss={() => setPickerOpen(false)}
          onSubmit={async (chosen) => {
            if (membershipDirty)
              throw new Error('Save or discard your changes before adding documents.')
            let added = 0
            try {
              for (const item of chosen) {
                await client.addCollectionMember(artifactId, item.id)
                added += 1
              }
              toast.success('Documents added')
            } catch (error) {
              const reason = error instanceof Error ? error.message : 'The request failed.'
              throw new Error(
                `${added} of ${chosen.length} documents were added. Retry the remaining ${chosen.length - added}. ${reason}`,
                { cause: error },
              )
            } finally {
              await refresh()
              setMembershipGeneration((value) => value + 1)
            }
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
