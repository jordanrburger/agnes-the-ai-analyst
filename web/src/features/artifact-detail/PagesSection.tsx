import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import {
  ConfirmAction,
  DialogShell,
  IndexSection,
  Note,
  StateView,
  Timestamp,
} from '../../patterns'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { ProseBlock } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type SpacePage } from './api'

type Draft = { id?: string; title: string; markdown: string; base?: number }

function PageDraft({
  initial,
  busy,
  error,
  onSave,
  onCancel,
}: {
  initial: Draft
  busy: boolean
  error?: string
  onSave: (draft: Draft) => void
  onCancel: () => void
}) {
  const titleId = useId()
  const bodyId = useId()
  const [draft, setDraft] = useState(initial)
  const [discard, setDiscard] = useState(false)
  const dirty = draft.title !== initial.title || draft.markdown !== initial.markdown
  const close = () => {
    if (!busy) {
      if (dirty) setDiscard(true)
      else onCancel()
    }
  }
  return (
    <>
      <LeaveGuard dirty={dirty} />
      <DialogShell
        open
        size="large"
        title={initial.id ? 'Edit page' : 'New page'}
        initialFocusId={titleId}
        error={error}
        onDismiss={close}
        actions={
          <>
            <Button variant="invisible" disabled={busy} onClick={close}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={busy || !draft.title.trim() || !draft.markdown.trim()}
              onClick={() => onSave(draft)}
            >
              {busy ? 'Publishing…' : 'Publish page'}
            </Button>
          </>
        }
      >
        <FormGroup>
          <Label htmlFor={titleId}>Title</Label>
          <TextInput
            id={titleId}
            value={draft.title}
            maxLength={500}
            onValueChange={(title) => setDraft((current) => ({ ...current, title }))}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={bodyId}>Markdown</Label>
          <Textarea
            id={bodyId}
            minRows={18}
            value={draft.markdown}
            onValueChange={(markdown) => setDraft((current) => ({ ...current, markdown }))}
          />
        </FormGroup>
      </DialogShell>
      <ConfirmAction
        open={discard}
        title="Discard unpublished changes?"
        body="Your published page stays unchanged."
        confirmLabel="Discard changes"
        busy={false}
        onCancel={() => setDiscard(false)}
        onConfirm={onCancel}
      />
    </>
  )
}

function PageRead({
  client,
  artifactId,
  page,
  canEdit,
  onClose,
  onEdit,
}: {
  client: ArtifactDetailApi
  artifactId: string
  page: SpacePage
  canEdit: boolean
  onClose: () => void
  onEdit: (draft: Draft) => void
}) {
  const [version, setVersion] = useState<number | undefined>()
  const [search, setSearch] = useState('')
  const content = useQuery({
    queryKey: ['artifact-detail', artifactId, 'page-content', page.id, version],
    queryFn: async () => {
      const first = await client.readPage(artifactId, page.id, version)
      let text = first.content
      let next = first.next_offset
      while (next !== null && next !== undefined) {
        const part = await client.readPage(artifactId, page.id, first.version, next)
        if (part.version !== first.version || part.sha256 !== first.sha256 || part.offset !== next)
          throw new Error('The page changed while loading. Open it again.')
        text += part.content
        if (part.next_offset !== null && part.next_offset !== undefined && part.next_offset <= next)
          throw new Error('Could not finish reading the page.')
        next = part.next_offset
      }
      return { ...first, content: text }
    },
  })
  const history = useQuery({
    queryKey: ['artifact-detail', artifactId, 'page-versions', page.id],
    queryFn: () => client.pageVersions(artifactId, page.id),
  })
  return (
    <DialogShell
      open
      size="large"
      title={page.title}
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose}>
            Close
          </Button>
          {canEdit && content.data && version === undefined && (
            <Button
              variant="secondary"
              onClick={() =>
                content.data &&
                onEdit({
                  id: page.id,
                  title: page.title,
                  markdown: content.data.content,
                  base: content.data.version,
                })
              }
            >
              Edit page
            </Button>
          )}
        </>
      }
    >
      {content.isPending ? (
        <StateView state="loading" message="Loading page" />
      ) : content.error ? (
        <Note tone="danger">{content.error.message}</Note>
      ) : (
        content.data && <ProseBlock source={content.data.content} />
      )}
      {version !== undefined && (
        <Button variant="secondary" onClick={() => setVersion(undefined)}>
          Show current version
        </Button>
      )}
      <IndexSection
        title="Page history"
        query={history}
        search={{
          label: 'Find a version',
          value: search,
          onChange: setSearch,
          searchText: (row) => [`v${row.number}`, row.title ?? '', row.note ?? ''],
        }}
        empty="No published versions."
        body={{
          messages: {
            loading: 'Loading…',
            empty: 'No records yet.',
            failed: 'Could not load records.',
          },
          rowKey: (row) => String(row.number),
          columns: [
            { id: 'version', header: 'Version', cell: (row) => `v${row.number}` },
            {
              id: 'date',
              header: 'Published',
              cell: (row) => <Timestamp value={row.finalized_at ?? null} />,
            },
            { id: 'note', header: 'Note', cell: (row) => row.note ?? '—' },
          ],
          onRowActivate: (row) => setVersion(row.number),
        }}
      />
    </DialogShell>
  )
}

export function PagesSection({
  client,
  artifactId,
  canEdit,
  pageId,
  onSelectPage,
}: {
  client: ArtifactDetailApi
  artifactId: string
  canEdit: boolean
  pageId?: string
  onSelectPage: (pageId: string | undefined) => void
}) {
  const cache = useQueryClient()
  const [search, setSearch] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [removing, setRemoving] = useState<SpacePage | null>(null)
  const pages = useQuery({
    queryKey: ['artifact-detail', artifactId, 'pages', canEdit],
    queryFn: async () =>
      (await client.pages(artifactId, canEdit)).filter((page) => page.id !== 'home'),
  })
  const selected = pages.data?.find((page) => page.id === pageId && !page.trashed_at)
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
  }
  const save = useMutation({
    mutationFn: (value: Draft) =>
      value.id && value.base
        ? client.publishPage(artifactId, value.id, {
            title: value.title.trim(),
            markdown: value.markdown,
            base_version: value.base,
          })
        : client.createPage(artifactId, { title: value.title.trim(), markdown: value.markdown }),
    onSuccess: () => {
      toast.success('Page published')
      setDraft(null)
      refresh()
    },
  })
  const lifecycle = useMutation({
    mutationFn: (page: SpacePage) =>
      page.trashed_at
        ? client.restorePage(artifactId, page.id)
        : client.trashPage(artifactId, page.id),
    onSuccess: (_data, page) => {
      toast.success(page.trashed_at ? 'Page restored' : 'Page moved to trash')
      setRemoving(null)
      refresh()
    },
  })
  return (
    <>
      <Note tone="neutral">
        Pages are additional Markdown notes inside this document and share its access. To link
        independent documents with their own addresses and permissions, use Artifact Collections.
      </Note>
      <IndexSection
        title="Pages in this document"
        query={pages}
        search={{
          label: 'Find a page',
          value: search,
          onChange: setSearch,
          searchText: (row) => row.title,
        }}
        actions={
          canEdit && (
            <Button
              variant="secondary"
              onClick={() => {
                save.reset()
                setDraft({ title: '', markdown: '' })
              }}
            >
              New page
            </Button>
          )
        }
        empty={
          canEdit
            ? 'No internal pages yet. Create a Markdown note within this document.'
            : 'No internal pages yet. An editor can add a Markdown note here.'
        }
        body={{
          messages: {
            loading: 'Loading…',
            empty: 'No records yet.',
            failed: 'Could not load records.',
          },
          rowKey: (row) => row.id,
          columns: [
            { id: 'title', header: 'Page', cell: (row) => row.title },
            {
              id: 'version',
              header: 'Version',
              cell: (row) => (row.head_version ? `v${row.head_version}` : '—'),
            },
            {
              id: 'availability',
              header: 'Availability',
              cell: (row) => (row.trashed_at ? 'In trash' : 'Available'),
            },
          ],
          onRowActivate: (row) => {
            if (!row.trashed_at) onSelectPage(row.id)
          },
          rowActions: {
            menu: (row) =>
              canEdit
                ? [
                    {
                      label: row.trashed_at ? 'Restore page' : 'Move to trash',
                      danger: !row.trashed_at,
                      onSelect: () => {
                        lifecycle.reset()
                        if (row.trashed_at) lifecycle.mutate(row)
                        else setRemoving(row)
                      },
                    },
                  ]
                : [],
            label: (row) => `Actions for ${row.title}`,
          },
        }}
      />
      {pageId && pages.isSuccess && !selected && (
        <Note
          tone="neutral"
          actions={[{ label: 'Close page', onClick: () => onSelectPage(undefined) }]}
        >
          This page is unavailable. It may have been removed or you may no longer have access.
        </Note>
      )}
      {lifecycle.error && <Note tone="danger">{lifecycle.error.message}</Note>}
      {selected && (
        <PageRead
          key={selected.id}
          client={client}
          artifactId={artifactId}
          page={selected}
          canEdit={canEdit}
          onClose={() => onSelectPage(undefined)}
          onEdit={(value) => {
            save.reset()
            onSelectPage(undefined)
            setDraft(value)
          }}
        />
      )}
      {draft && (
        <PageDraft
          initial={draft}
          busy={save.isPending}
          error={save.error?.message}
          onSave={(value) => save.mutate(value)}
          onCancel={() => setDraft(null)}
        />
      )}
      <ConfirmAction
        open={removing !== null}
        title="Move page to trash?"
        body="The page can be restored with its history."
        confirmLabel="Move to trash"
        busy={lifecycle.isPending}
        error={lifecycle.error?.message}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && lifecycle.mutate(removing)}
      />
    </>
  )
}
