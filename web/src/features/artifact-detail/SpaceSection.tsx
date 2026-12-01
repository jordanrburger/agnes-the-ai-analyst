import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { TitleCell, IndexSection, Note } from '../../patterns'
import { toast } from '../../patterns/toast'
import { ancestorsOf, useAllSpaces } from '../artifacts-filters/AddToSpaceDialog'
import { KEYS, type ArtifactDetailApi } from './api'
import { AddArtifactsDialog, offerUndo } from './AddArtifactsDialog'
import { InSpaces, lockedNote } from './InSpaces'
import { SpaceCuration } from './SpaceCuration'
import { spaceManageHref, spaceReaderHref, memberSpacePath } from './model'
import { humanError } from '../../api/errorMessages'
import { useUrlSearchTerm } from '../../patterns/listState'

export function SpaceSection({
  client,
  artifactId,
  spaceTitle,
  enabled,
  canEdit,
  readerEnabled,
  readerUrl,
  spaceShareId,
  ancestorPath,
}: {
  client: ArtifactDetailApi
  artifactId: string
  spaceTitle: string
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
  const { term: memberSearch, setTerm: setMemberSearch } = useUrlSearchTerm('space_items_q')
  const members = useQuery({
    queryKey: ['artifact-detail', artifactId, 'space-members'],
    queryFn: () => client.spaceMembers(artifactId),
    enabled,
  })
  const parents = useQuery({
    queryKey: ['artifact-detail', artifactId, 'spaces'],
    queryFn: () => client.spaces(artifactId),
  })
  const spaces = useAllSpaces(() => client.allSpaces(), enabled && canEdit && pickerOpen)
  const locked = members.data?.locked_count ?? 0
  const refresh = async () => {
    await Promise.all([
      cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) }),
      cache.invalidateQueries({ queryKey: ['artifact-spaces'] }),
    ])
    setMembershipGeneration((value) => value + 1)
  }
  const change = useMutation({
    meta: { errorShownInline: true },
    mutationFn: async (action: { kind: 'enable' | 'remove'; id?: string }) => {
      if (membershipDirty)
        throw new Error('Save or discard your changes before changing what’s in the space.')
      if (action.kind === 'enable') await client.setSpace(artifactId, true)
      else if (action.id) await client.removeSpaceMember(artifactId, action.id)
    },
    onSuccess: async (_data, action) => {
      const member = members.data?.data.find((row) => row.id === action.id)
      await refresh()
      if (action.kind === 'enable') toast.success('Space created')
      else if (!member) toast.success(`Removed from ${spaceTitle}`)
      else
        offerUndo(
          client,
          artifactId,
          `Removed “${member.title}” from ${spaceTitle}`,
          [
            {
              id: member.id,
              title: member.title,
              op: 'remove',
              position: member.position,
              group_label: member.group_label,
            },
          ],
          refresh,
        )
    },
  })
  const remove = (member: { id: string }) => change.mutate({ kind: 'remove', id: member.id })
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
      empty={canEdit ? 'No artifacts yet. Use Add artifacts to put some in.' : 'No artifacts yet.'}
      body={{
        messages: {
          loading: 'Loading…',
          empty: 'No artifacts yet.',
          failed: 'Couldn’t load the artifacts in this space.',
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
                    onSelect: () => remove(row),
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
          Use as a space home
        </Button>
      )}
      {members.error && (
        <Note tone="danger" actions={[{ label: 'Retry', onClick: () => void members.refetch() }]}>
          Couldn’t load the artifacts in this space. Try again before changing what’s in it.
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
                ? 'The artifacts in this space couldn’t be loaded.'
                : undefined
          }
          onClick={() => setPickerOpen(true)}
        >
          Add artifacts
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
          onRemove={remove}
          onDirtyChange={setMembershipDirty}
          membershipBusy={change.isPending}
          errorFallback={memberList}
        />
      )}
      {enabled && !(readerEnabled && canEdit) && memberList}
      {enabled && !(readerEnabled && canEdit) && locked > 0 && (
        <Note tone="neutral">{lockedNote(members.data?.data.length ?? 0, locked)}</Note>
      )}
      {enabled && canEdit && pickerOpen && members.data && (
        <AddArtifactsDialog
          client={client}
          spaceId={artifactId}
          spaceTitle={spaceTitle}
          members={members.data.data}
          locked={locked}
          inside={ancestorsOf(artifactId, spaces.data ?? [])}
          checking={spaces.isPending}
          onApplied={refresh}
          onDone={() => setPickerOpen(false)}
        />
      )}
      {parents.error ? (
        <Note tone="danger" actions={[{ label: 'Retry', onClick: () => void parents.refetch() }]}>
          Couldn’t load the spaces this is in.
        </Note>
      ) : parents.data && (parents.data.data.length > 0 || parents.data.locked_count > 0) ? (
        <p className="tw:m-0">
          <InSpaces spaces={parents.data.data} locked={parents.data.locked_count} />
        </p>
      ) : parents.data && !enabled && canEdit ? (
        <p className="tw:m-0">Not in a space yet.</p>
      ) : null}
    </>
  )
}
