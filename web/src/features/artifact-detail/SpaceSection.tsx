import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { TitleCell, ConfirmAction, IndexSection, Note, ResourcePicker } from '../../patterns'
import { toast } from '../../patterns/toast'
import { pluralize } from '../../patterns/pluralize'
import { KEYS, type ArtifactDetailApi } from './api'
import { SpaceCuration } from './SpaceCuration'
import { spaceManageHref, spaceReaderHref, memberSpacePath } from './model'
import { humanError } from '../../api/errorMessages'

export function SpaceSection({
  client,
  artifactId,
  enabled,
  canEdit,
  readerEnabled,
  readerUrl,
  spaceShareId,
  ancestorPath,
}: {
  client: ArtifactDetailApi
  artifactId: string
  enabled: boolean
  canEdit: boolean
  readerEnabled: boolean
  readerUrl: string | null | undefined
  spaceShareId?: string | null
  ancestorPath: string[]
}) {
  const path = memberSpacePath(ancestorPath, readerEnabled ? spaceShareId : undefined)
  const parentShareId = readerEnabled ? spaceShareId : undefined
  const cache = useQueryClient()
  const [pickerOpen, setPickerOpen] = useState(false)
  const [membershipDirty, setMembershipDirty] = useState(false)
  const [membershipGeneration, setMembershipGeneration] = useState(0)
  const [memberSearch, setMemberSearch] = useState('')
  const [parentSearch, setParentSearch] = useState('')
  const [removing, setRemoving] = useState<{ id: string; title: string } | null>(null)
  const members = useQuery({
    queryKey: ['artifact-detail', artifactId, 'space-members'],
    queryFn: () => client.spaceMembers(artifactId),
    enabled,
  })
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'spaces'],
    queryFn: () => client.spaces(artifactId),
  })
  const refresh = async () => {
    await cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
  }
  const change = useMutation({
    meta: { errorShownInline: true },
    mutationFn: async (action: { kind: 'enable' | 'remove'; id?: string }) => {
      if (membershipDirty)
        throw new Error('Save or discard your changes before changing membership.')
      if (action.kind === 'enable') await client.setSpace(artifactId, true)
      else if (action.id) await client.removeSpaceMember(artifactId, action.id)
    },
    onSuccess: async (_data, action) => {
      toast.success(action.kind === 'enable' ? 'Space created' : 'Artifact removed from space')
      setRemoving(null)
      await refresh()
      setMembershipGeneration((value) => value + 1)
    },
  })
  const memberList = (
    <IndexSection
      title="Artifacts in this space"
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
                    ? (spaceReaderHref(row.url, readerUrl, parentShareId, path) ??
                      spaceManageHref(row.id, parentShareId, path))
                    : spaceManageHref(row.id, parentShareId, path)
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
                    href: spaceManageHref(row.id, parentShareId, path),
                  },
                  {
                    label: 'Remove from space',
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
      {change.error && <Note tone="danger">{humanError(change.error)}</Note>}
      {!enabled && canEdit && (
        <Button
          variant="secondary"
          disabled={change.isPending}
          onClick={() => change.mutate({ kind: 'enable' })}
        >
          Use as a space homepage
        </Button>
      )}
      {members.error && (
        <Note tone="danger" actions={[{ label: 'Retry', onClick: () => void members.refetch() }]}>
          Could not load space members. Retry before changing membership.
        </Note>
      )}
      {enabled && canEdit && (
        <Button
          variant="secondary"
          disabled={change.isPending || members.isPending}
          disabledReason={
            membershipDirty
              ? 'Save or discard your changes to the space first.'
              : members.error
                ? 'The documents in this space could not be loaded.'
                : undefined
          }
          onClick={() => setPickerOpen(true)}
        >
          Add documents
        </Button>
      )}
      {enabled && readerEnabled && canEdit && (
        <SpaceCuration
          key={membershipGeneration}
          client={client}
          artifactId={artifactId}
          readerUrl={readerUrl}
          spaceShareId={parentShareId}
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
          Some artifacts are unavailable to you. Space membership does not change their access.
        </Note>
      )}
      {enabled && canEdit && pickerOpen && (
        <ResourcePicker
          open={pickerOpen}
          title="Add documents to space"
          source={`artifact-space-${artifactId}`}
          noun={{ one: 'document', other: 'documents' }}
          kinds={[
            {
              key: 'artifact',
              label: 'Artifacts',
              glyph: 'doc',
              search: (term, offset) => client.searchSpaceCandidates(term, offset),
            },
          ]}
          unavailable={(item) =>
            item.id === artifactId
              ? 'This is the space homepage.'
              : members.data?.data.some((member) => member.id === item.id)
                ? 'Already in this space.'
                : null
          }
          held={(item) => members.data?.data.some((member) => member.id === item.id) === true}
          footer={
            <Note tone="neutral">
              Search all artifacts you can access. Adding a document does not change who can read
              it.
            </Note>
          }
          submitLabel={(count) => `Add ${pluralize(count, 'document')}`}
          onDismiss={() => setPickerOpen(false)}
          onSubmit={async (chosen) => {
            if (membershipDirty)
              throw new Error('Save or discard your changes before adding documents.')
            let added = 0
            try {
              for (const item of chosen) {
                await client.addSpaceMember(artifactId, item.id)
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
          label: 'Find a space',
          value: parentSearch,
          onChange: setParentSearch,
          searchText: (row) => row.title,
        }}
        empty="No accessible spaces link to this artifact."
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
              header: 'Space',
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
      {parents.data?.partial && <Note tone="neutral">Some spaces are unavailable to you.</Note>}
      <ConfirmAction
        open={removing !== null}
        title="Remove from space?"
        body={
          removing
            ? `${removing.title} will remain available at its existing location. Only its membership is removed.`
            : undefined
        }
        confirmLabel="Remove from space"
        busy={change.isPending}
        error={change.error ? humanError(change.error) : undefined}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && change.mutate({ kind: 'remove', id: removing.id })}
      />
    </>
  )
}
