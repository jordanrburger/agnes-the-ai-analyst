import { Button, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import {
  AppLink,
  ReadMore,
  ReorderList,
  ResourcePicker,
  SidePanelSection,
  StateView,
  type ReorderItem,
} from '../../../patterns'
import { SettingGroup, SettingRow } from '../../../patterns/SettingRow'
import { toast } from '../../../patterns/toast'
import { artifactDetailApi, KEYS } from '../../artifact-detail/api'
import { spaceManageHref } from '../../artifact-detail/model'
import { SelectRow, SwitchRow, errorText } from './autosave'
import { pluralize } from '../../../patterns/pluralize'

type Curation = components['schemas']['SpaceCuration']
type CurationInput = components['schemas']['SpaceCurationInput']
type Member = { id: string; group_label?: string | null }

const HOME = [
  { value: 'index', label: 'Automatic overview' },
  { value: 'authored', label: 'This page as written' },
]
const LAYOUT = [
  { value: 'cards', label: 'Cards' },
  { value: 'compact', label: 'Compact cards' },
  { value: 'list', label: 'List' },
]

function GroupField({
  value,
  listId,
  title,
  disabled,
  onSave,
}: {
  value: string
  listId: string
  title: string
  disabled: boolean
  onSave: (next: string) => Promise<void>
}) {
  const [draft, setDraft] = useState(value)
  return (
    <span className="tw:block tw:w-36">
      <TextInput
        aria-label={`Group for ${title}`}
        placeholder="No group"
        value={draft}
        list={listId}
        disabled={disabled}
        maxLength={200}
        onValueChange={setDraft}
        onBlur={() => {
          const next = draft.trim()
          if (next !== value) onSave(next).catch(() => setDraft(value))
        }}
        onKeyDown={(event: { key: string; target: EventTarget }) => {
          if (event.key === 'Enter') (event.target as HTMLInputElement).blur()
        }}
      />
    </span>
  )
}

export function SpaceSettings({
  api,
  id,
  isSpace,
  manage,
  spacePath,
}: {
  api: ApiClient
  id: string
  isSpace: boolean
  manage: boolean
  spacePath: string[]
}) {
  const client = artifactDetailApi(api)
  const cache = useQueryClient()
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const curation = useQuery({
    queryKey: ['artifact-detail', id, 'space-curation'],
    queryFn: () => client.spaceCuration(id) as Promise<Curation>,
    enabled: isSpace,
  })
  const members = useQuery({
    queryKey: ['artifact-detail', id, 'space-members'],
    queryFn: () => client.spaceMembers(id),
    enabled: isSpace,
  })
  const parents = useQuery({
    queryKey: ['artifact-detail', id, 'spaces'],
    queryFn: () => client.spaces(id),
  })
  const curationKey = ['artifact-detail', id, 'space-curation']
  const refresh = () =>
    Promise.all([
      cache.invalidateQueries({
        queryKey: KEYS.detail(id),
        predicate: (query) => query.queryKey[2] !== 'space-curation',
      }),
      cache.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
    ])
  const chain = useRef<Promise<unknown>>(Promise.resolve())
  const queue = <T,>(task: () => Promise<T>) => {
    const queued = chain.current.then(task, task)
    chain.current = queued.catch(() => undefined)
    return queued
  }

  const body = (next: Curation): CurationInput => ({
    base_revision: next.revision,
    base_incarnation: next.incarnation,
    home_mode: next.home_mode,
    index_layout: next.index_layout,
    navigation_enabled: next.navigation_enabled,
    ...(next.map_enabled ? { map_initially_open: next.map_initially_open } : {}),
    members: next.members.map((m) => ({ id: m.id, group_label: m.group_label ?? null })),
  })

  const save = (patch: (current: Curation) => Partial<Curation>, { loud = false } = {}) => {
    const run = async () => {
      const current = cache.getQueryData<Curation>(curationKey)
      if (!current) return
      const next = { ...current, ...patch(current) }
      cache.setQueryData(curationKey, next)
      try {
        const saved = (await client.saveSpaceCuration(id, body(next))) as Curation
        cache.setQueryData(curationKey, saved)
        toast.success('Space settings saved.')
      } catch (error) {
        if (loud) toast.error(errorText(error, 'That change couldn’t be saved.'))
        await cache.invalidateQueries({ queryKey: curationKey })
        throw error
      } finally {
        void refresh()
      }
    }
    return queue(run)
  }
  const changeMembers = (task: () => Promise<unknown>) =>
    queue(async () => {
      try {
        await task()
      } finally {
        await cache.refetchQueries({ queryKey: curationKey })
        void refresh()
      }
    })

  const titles = new Map((members.data?.data ?? []).map((m) => [m.id, m.title]))
  const order: Member[] = curation.data?.members ?? []
  const groups = [...new Set(order.map((m) => m.group_label).filter((g): g is string => !!g))]
  const locked = curation.data?.partial === true
  const path = [...spacePath]

  const move = (from: number, to: number, memberId: string) =>
    void save(
      (c) => {
        const next = [...c.members]
        const at = next.findIndex((m) => m.id === memberId)
        if (at < 0) return {}
        const [item] = next.splice(at, 1)
        const target = Math.max(0, Math.min(next.length, at + (to - from)))
        if (item) next.splice(target, 0, item)
        return { members: next }
      },
      { loud: true },
    ).catch(() => undefined)
  const setGroup = (memberId: string, label: string) =>
    save(
      (c) => ({
        members: c.members.map((m) =>
          m.id === memberId ? { ...m, group_label: label || null } : m,
        ),
      }),
      { loud: true },
    )
  const remove = async (memberId: string) => {
    const index = order.findIndex((m) => m.id === memberId)
    const removed = order[index]
    const title = titles.get(memberId) ?? 'The document'
    try {
      await changeMembers(() => client.removeSpaceMember(id, memberId))
      toast.success(`${title} removed from this space`, {
        action: {
          label: 'Undo',
          onClick: () => {
            void (async () => {
              await changeMembers(() => client.addSpaceMember(id, memberId))
              if (locked || !removed) {
                toast.success(`${title} is back, at the end of the list`)
                return
              }
              await save(
                (c) => {
                  const rest = c.members.filter((m) => m.id !== memberId)
                  rest.splice(Math.min(index, rest.length), 0, removed)
                  return { members: rest }
                },
                { loud: true },
              )
            })().catch((error) => toast.error(errorText(error, 'It couldn’t be put back.')))
          },
        },
      })
    } catch (error) {
      toast.error(errorText(error, 'It couldn’t be removed.'))
    }
  }
  const setSpace = async (enabled: boolean) => {
    setBusy(true)
    try {
      await client.setSpace(id, enabled)
      toast.success(enabled ? 'This is a space now' : 'This is no longer a space')
      await refresh()
    } catch (error) {
      toast.error(errorText(error, 'That didn’t work.'))
    } finally {
      setBusy(false)
    }
  }

  const appears = parents.data?.data ?? []
  const appearsIn = appears.length > 0 && (
    <SettingRow
      label="Appears in"
      description={appears.map((space, index) => (
        <span key={space.id}>
          {index > 0 && ', '}
          <AppLink href={spaceManageHref(space.id)}>{space.title}</AppLink>
        </span>
      ))}
      control={() => null}
    />
  )

  if (!isSpace)
    return (
      <SidePanelSection title="Space">
        <SettingGroup>
          {manage && (
            <SettingRow
              label="Make this a space"
              description="Gather other artifacts here and give readers a path through them."
              control={() => (
                <Button
                  variant="secondary"
                  size="small"
                  isLoading={busy}
                  onClick={() => void setSpace(true)}
                >
                  Make it a space
                </Button>
              )}
            />
          )}
          {appearsIn}
        </SettingGroup>
      </SidePanelSection>
    )

  if (curation.isPending || members.isPending)
    return <StateView state="loading" message="Loading the space…" />
  if (curation.isError || !curation.data)
    return (
      <StateView
        state="failed"
        message="The space couldn’t be loaded."
        action={
          <Button variant="secondary" size="small" onClick={() => void curation.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const c = curation.data
  const count = order.length
  const items: ReorderItem[] = order.map((m) => {
    const title = titles.get(m.id) ?? 'An artifact you can’t open'
    return {
      id: m.id,
      title,
      href: titles.has(m.id) ? spaceManageHref(m.id, path.at(-1), path) : undefined,
      end: manage ? (
        <GroupField
          key={`${m.id}:${m.group_label ?? ''}`}
          value={m.group_label ?? ''}
          listId={`space-groups-${id}`}
          title={title}
          disabled={locked}
          onSave={(next) => setGroup(m.id, next)}
        />
      ) : m.group_label ? (
        <span className="tw:text-sm tw:text-muted-foreground">{m.group_label}</span>
      ) : undefined,
      menu: manage
        ? [{ label: 'Remove from this space', danger: true, onSelect: () => void remove(m.id) }]
        : undefined,
    }
  })

  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <SidePanelSection title="Space">
        <SettingGroup>
          <SelectRow
            label="Home page"
            description="What readers see when they open this space."
            value={c.home_mode}
            items={HOME}
            disabled={!manage || locked}
            save={(next) => save(() => ({ home_mode: next as Curation['home_mode'] }))}
          />
          {c.home_mode === 'index' && (
            <SelectRow
              label="Overview layout"
              value={c.index_layout}
              items={LAYOUT}
              disabled={!manage || locked}
              save={(next) => save(() => ({ index_layout: next as Curation['index_layout'] }))}
            />
          )}
          <SwitchRow
            label="Show the path on the published page"
            description="A slim bar with the way back through the space."
            checked={c.navigation_enabled}
            disabled={!manage || locked}
            save={(next) => save(() => ({ navigation_enabled: next }))}
          />
          {c.map_enabled && (
            <SwitchRow
              label="Open the map when readers arrive"
              description="Readers can always open it themselves."
              checked={c.map_initially_open}
              disabled={!manage || locked}
              save={(next) => save(() => ({ map_initially_open: next }))}
            />
          )}
          {appearsIn}
        </SettingGroup>
        <div className="tw:text-sm tw:text-muted-foreground">
          <ReadMore lines={1}>
            Being in a space never shares a document. Readers see the titles of documents they can’t
            open, with a lock and a way to ask for access. Scripts in a page written as HTML can
            read the space’s titles, roles and structure, but never another document’s content or
            data.
          </ReadMore>
        </div>
      </SidePanelSection>
      <SidePanelSection
        title={pluralize(count, 'document')}
        description={
          locked
            ? 'Some documents here aren’t visible to you, so the order and groups can’t be changed.'
            : 'Drag to reorder. Documents with the same group are listed together.'
        }
        end={
          manage ? (
            <Button variant="secondary" size="small" onClick={() => setPicking(true)}>
              Add documents
            </Button>
          ) : undefined
        }
      >
        <datalist id={`space-groups-${id}`}>
          {groups.map((g) => (
            <option key={g} value={g} />
          ))}
        </datalist>
        <ReorderList
          label="Documents in this space"
          items={items}
          onMove={manage && !locked ? move : undefined}
          empty="No documents yet. Add the first one."
        />
        {manage && (
          <SettingGroup>
            <SettingRow
              label="Stop being a space"
              description={
                count > 0
                  ? `Remove its ${count === 1 ? 'document' : `${count} documents`} first. The page itself stays.`
                  : 'The page stays as an ordinary artifact.'
              }
              control={() => (
                <Button
                  variant="secondary"
                  size="small"
                  disabled={count > 0}
                  disabledReason={count > 0 ? 'Remove its documents first.' : undefined}
                  isLoading={busy}
                  onClick={() => void setSpace(false)}
                >
                  Stop
                </Button>
              )}
            />
          </SettingGroup>
        )}
      </SidePanelSection>
      {picking && (
        <ResourcePicker
          open={picking}
          title="Add documents to this space"
          source={`artifact-space-${id}`}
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
            item.id === id
              ? 'This is the space itself.'
              : order.some((m) => m.id === item.id)
                ? 'Already in this space.'
                : null
          }
          submitLabel={(n) => `Add ${pluralize(n, 'document')}`}
          onDismiss={() => setPicking(false)}
          onSubmit={async (chosen) => {
            let added = 0
            try {
              for (const item of chosen) {
                await client.addSpaceMember(id, item.id)
                added += 1
              }
              toast.success(added === 1 ? 'Document added' : `${added} documents added`)
              setPicking(false)
            } catch (error) {
              throw new Error(
                `${added} of ${chosen.length} were added. ${errorText(error, 'Try the rest again.')}`,
                { cause: error },
              )
            } finally {
              await refresh()
            }
          }}
        />
      )}
    </div>
  )
}
