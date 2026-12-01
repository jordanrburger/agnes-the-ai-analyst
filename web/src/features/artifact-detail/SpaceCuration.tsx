import { Button, FormGroup, Label, Select, Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { AppLink, ConfirmAction, EditableRows, Note, StateView, TitleCell } from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi } from './api'
import { spaceManageHref, spaceReaderHref } from './model'
import { humanError } from '../../api/errorMessages'
import { useUrlSearchTerm } from '../../patterns/listState'

type Curation = Awaited<ReturnType<ArtifactDetailApi['spaceCuration']>>
type Members = Awaited<ReturnType<ArtifactDetailApi['spaceMembers']>>

export function SpaceCuration({
  client,
  artifactId,
  readerUrl,
  spaceShareId,
  memberPath,
  ancestorPath,
  members,
  onRemove,
  onDirtyChange,
  membershipBusy,
  errorFallback,
}: {
  client: ArtifactDetailApi
  artifactId: string
  readerUrl: string | null | undefined
  spaceShareId?: string | null
  memberPath: string[]
  ancestorPath: string[]
  members: Members | undefined
  onRemove: (member: { id: string; title: string }) => void
  onDirtyChange: (dirty: boolean) => void
  membershipBusy: boolean
  errorFallback: ReactNode
}) {
  const curation = useQuery({
    queryKey: ['artifact-detail', artifactId, 'space-curation'],
    queryFn: () => client.spaceCuration(artifactId),
  })
  if (curation.isPending) return <StateView state="loading" message="Loading space settings" />
  if (curation.error && !curation.data)
    return (
      <>
        <Note
          tone="neutral"
          icon="danger"
          details={{ summary: 'Technical details', body: curation.error.message }}
          actions={[{ label: 'Retry', onClick: () => void curation.refetch() }]}
        >
          Couldn’t load the space settings. You can still open, change or remove the artifacts you
          can open below, then retry.
        </Note>
        {errorFallback}
      </>
    )
  if (!curation.data) return null
  return (
    <CurationDraft
      latest={curation.data}
      client={client}
      artifactId={artifactId}
      readerUrl={readerUrl}
      spaceShareId={spaceShareId}
      memberPath={memberPath}
      ancestorPath={ancestorPath}
      members={members}
      onRemove={onRemove}
      onDirtyChange={onDirtyChange}
      membershipBusy={membershipBusy}
      reload={async () => {
        const result = await curation.refetch()
        if (result.error) throw result.error
        return result.data!
      }}
    />
  )
}

function CurationDraft({
  latest,
  client,
  artifactId,
  readerUrl,
  spaceShareId,
  memberPath,
  ancestorPath,
  members,
  reload,
  onRemove,
  onDirtyChange,
  membershipBusy,
}: {
  latest: Curation
  client: ArtifactDetailApi
  artifactId: string
  readerUrl: string | null | undefined
  spaceShareId?: string | null
  memberPath: string[]
  ancestorPath: string[]
  members: Members | undefined
  reload: () => Promise<Curation>
  onRemove: (member: { id: string; title: string }) => void
  onDirtyChange: (dirty: boolean) => void
  membershipBusy: boolean
}) {
  const id = useId()
  const cache = useQueryClient()
  const [baseline, setBaseline] = useState(latest)
  const [draft, setDraft] = useState(latest)
  const { term: search, setTerm: setSearch } = useUrlSearchTerm('space_items_q')
  const [rowDirty, setRowDirty] = useState(false)
  const [invalid, setInvalid] = useState(0)
  const [generation, setGeneration] = useState(0)
  const [confirmReload, setConfirmReload] = useState(false)
  const [conflict, setConflict] = useState(false)
  const dirty =
    rowDirty ||
    draft.home_mode !== baseline.home_mode ||
    draft.index_layout !== baseline.index_layout ||
    draft.navigation_enabled !== baseline.navigation_enabled ||
    draft.map_initially_open !== baseline.map_initially_open
  useEffect(() => {
    onDirtyChange(dirty)
    return () => onDirtyChange(false)
  }, [dirty, onDirtyChange])
  const stale =
    conflict || latest.revision !== baseline.revision || latest.incarnation !== baseline.incarnation
  const partial =
    latest.partial ||
    members?.partial ||
    !members ||
    baseline.members.some((member) => !members.data.some((row) => row.id === member.id))
  const reset = (value: Curation) => {
    setBaseline(value)
    setDraft(value)
    setRowDirty(false)
    setInvalid(0)
    setGeneration((current) => current + 1)
    setConflict(false)
    setConfirmReload(false)
  }
  const refresh = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: reload,
    onSuccess: reset,
  })
  const save = useMutation({
    meta: { errorShownInline: true },
    mutationFn: () =>
      client.saveSpaceCuration(artifactId, {
        base_revision: baseline.revision,
        base_incarnation: baseline.incarnation,
        home_mode: draft.home_mode,
        index_layout: draft.index_layout,
        navigation_enabled: draft.navigation_enabled,
        members: draft.members,
        ...(latest.map_enabled ? { map_initially_open: draft.map_initially_open } : {}),
      }),
    onSuccess: async () => {
      toast.success('Space saved')
      setRowDirty(false)
      setBaseline(draft)
      await cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
      reset(await reload())
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) {
        setConflict(true)
        await cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
      }
    },
  })
  const busy = save.isPending || refresh.isPending || membershipBusy
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <LeaveGuard dirty={dirty} tabParam="view" />
      {readerUrl && (
        <AppLink
          href={
            spaceReaderHref(readerUrl, readerUrl, ancestorPath.at(-1), ancestorPath) ?? readerUrl
          }
          external
        >
          Preview space home
        </AppLink>
      )}
      {stale && (
        <Note
          tone="warn"
          actions={[
            {
              label: 'Reload latest settings',
              onClick: () => (dirty ? setConfirmReload(true) : refresh.mutate()),
            },
          ]}
        >
          The space changed, or some of its artifacts are ones you can’t open. Your draft is kept.
          Reload the latest settings before saving.
        </Note>
      )}
      <FormGroup>
        <Label htmlFor={`${id}-mode`}>Space home</Label>
        <Select
          id={`${id}-mode`}
          disabled={busy || partial}
          value={draft.home_mode}
          items={[
            { value: 'authored', label: 'Authored content' },
            { value: 'index', label: 'Automatic overview' },
          ]}
          onValueChange={(value) => {
            if (value === 'authored' || value === 'index')
              setDraft((current) => ({ ...current, home_mode: value }))
          }}
        />
      </FormGroup>
      {draft.home_mode === 'index' && (
        <FormGroup>
          <Label htmlFor={`${id}-layout`}>Overview layout</Label>
          <Select
            id={`${id}-layout`}
            disabled={busy || partial}
            value={draft.index_layout}
            items={[
              { value: 'cards', label: 'Cards' },
              { value: 'compact', label: 'Compact' },
              { value: 'list', label: 'List' },
            ]}
            onValueChange={(value) => {
              if (value === 'cards' || value === 'compact' || value === 'list')
                setDraft((current) => ({ ...current, index_layout: value }))
            }}
          />
        </FormGroup>
      )}
      <Switch
        checked={draft.navigation_enabled}
        disabled={busy || partial}
        onCheckedChange={(navigation_enabled) =>
          setDraft((current) => ({ ...current, navigation_enabled }))
        }
        aria-label="Show space navigation"
      >
        Show space navigation
      </Switch>
      <p className="tw:m-0 tw:text-muted-foreground">
        The root space’s setting controls navigation for the whole active path. When opened
        directly, this space uses its own setting. The artifact’s reader menu is controlled
        separately.
      </p>
      {latest.map_enabled && (
        <>
          <Switch
            checked={draft.map_initially_open}
            disabled={busy || partial}
            onCheckedChange={(map_initially_open) =>
              setDraft((current) => ({ ...current, map_initially_open }))
            }
            aria-label="Open space map on arrival"
          >
            Open space map on arrival
          </Switch>
          <p className="tw:m-0 tw:text-muted-foreground">
            Readers can always open or close the map, including on a space home you wrote yourself.
            Anyone who can open this space sees the titles of the artifacts directly in it on the
            map, including ones they can’t open. That includes visitors to a public space. Access
            doesn’t change; what’s inside an artifact they can’t open stays hidden. Scripts in
            authored HTML can also read the navigation names, roles and structure, even if their
            author cannot open the space. Document contents and live data retain their own access
            rules.
          </p>
        </>
      )}
      <p className="tw:m-0 tw:text-muted-foreground">
        Changing what the space home shows keeps the content you wrote and its version history. Set
        each artifact’s order and optional group below; lower numbers appear first.
      </p>
      {partial && (
        <Note tone="neutral">
          Some artifacts in this space are ones you can’t open. Group, order and space home settings
          can’t be saved until you can open all of them. You can still open, change or remove the
          ones below.
        </Note>
      )}
      <EditableRows
        key={generation}
        label="Artifacts in this space"
        rows={baseline.members}
        rowKey={(row) => row.id}
        rowLabel={(row) =>
          members?.data.find((member) => member.id === row.id)?.title ?? 'Artifact you can’t open'
        }
        describe={{
          header: 'Artifact',
          cell: (row) => {
            const member = members?.data.find((item) => item.id === row.id)
            return member ? (
              <TitleCell
                title={member.title}
                href={
                  spaceReaderHref(member.url, readerUrl, spaceShareId, memberPath) ??
                  spaceManageHref(row.id, spaceShareId, memberPath)
                }
              />
            ) : (
              'Artifact you can’t open'
            )
          },
        }}
        rowActions={{
          label: (row) =>
            `Actions for ${members?.data.find((item) => item.id === row.id)?.title ?? 'artifact'}`,
          menu: (row) => {
            const member = members?.data.find((item) => item.id === row.id)
            return member
              ? [
                  {
                    label: 'Edit artifact',
                    href: spaceManageHref(member.id, spaceShareId, memberPath),
                  },
                  {
                    label: 'Remove from space',
                    danger: true,
                    disabled: busy || dirty,
                    disabledReason: dirty ? 'Save or discard your changes first.' : undefined,
                    onSelect: () => onRemove({ id: member.id, title: member.title }),
                  },
                ]
              : []
          },
        }}
        columns={[
          {
            id: 'group',
            header: 'Group',
            kind: 'text',
            placeholder: 'No group',
            validate: (value) => (value.length > 200 ? 'Use at most 200 characters.' : undefined),
          },
          {
            id: 'order',
            header: 'Order',
            kind: 'text',
            validate: (value, _values, all) => {
              const position = Number(value)
              if (
                !value.trim() ||
                !Number.isSafeInteger(position) ||
                position < 1 ||
                position > baseline.members.length
              )
                return `Use a whole number from 1 to ${baseline.members.length}.`
              return all.filter((row) => Number(row.order) === position).length > 1
                ? 'Each artifact needs a different order.'
                : undefined
            },
          },
        ]}
        initial={(row) => ({
          group: row.group_label ?? '',
          order: String(baseline.members.indexOf(row) + 1),
        })}
        search={{
          value: search,
          onChange: setSearch,
          searchText: (row, values) => [
            members?.data.find((member) => member.id === row.id)?.title ?? '',
            values.group ?? '',
          ],
        }}
        onDirtyChange={setRowDirty}
        onChange={(entries, errors) => {
          setInvalid(errors)
          setDraft((current) => ({
            ...current,
            members: [...entries]
              .sort((a, b) => Number(a.values.order) - Number(b.values.order))
              .map(({ row, values }) => ({
                id: row.id,
                group_label: values.group?.trim() || null,
              })),
          }))
        }}
        disabled={busy || partial}
        empty="No artifacts yet. Use Add artifacts, then give each a group or change the order."
      />
      {dirty && (
        <Note tone="neutral">
          Save or discard your changes before adding or removing artifacts.
        </Note>
      )}
      {(save.error || refresh.error) && (
        <Note
          tone="neutral"
          icon="danger"
          details={{ summary: 'Technical details', body: (save.error ?? refresh.error)?.message }}
        >
          Couldn’t save the space. Check the settings and try again.
        </Note>
      )}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          variant="primary"
          disabled={busy}
          disabledReason={
            !dirty
              ? 'Nothing to save yet.'
              : invalid > 0
                ? 'Fix the highlighted fields first.'
                : stale
                  ? 'The space changed since you opened it. Reload to see the latest.'
                  : partial
                    ? members
                      ? 'You can’t save group, order or space home while some artifacts in it are ones you can’t open.'
                      : 'Loading the artifacts in this space…'
                    : undefined
          }
          onClick={() => save.mutate()}
        >
          {save.isPending ? 'Saving…' : 'Save space'}
        </Button>
        <Button
          variant="invisible"
          disabled={busy}
          disabledReason={dirty ? undefined : 'Nothing to discard.'}
          onClick={() => {
            reset(baseline)
            save.reset()
          }}
        >
          Discard changes
        </Button>
      </div>
      <ConfirmAction
        open={confirmReload}
        title="Discard changes and reload?"
        body="Your unsaved group, order, navigation and space home changes will be replaced by the latest saved settings."
        confirmLabel="Discard and reload"
        busy={refresh.isPending}
        error={refresh.error ? humanError(refresh.error) : undefined}
        onCancel={() => setConfirmReload(false)}
        onConfirm={() => refresh.mutate()}
      />
    </div>
  )
}
