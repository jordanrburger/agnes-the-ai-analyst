import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Pencil } from '@keboola/design/icons'
import { useRouteContext } from '@tanstack/react-router'
import { useCallback, useId, useState } from 'react'
import {
  AppLink,
  ConfirmAction,
  DialogShell,
  IndexSection,
  IconButton,
  Note,
  StateView,
  Timestamp,
  TitleCell,
} from '../../patterns'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { ProseBlock } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import { pageDepths, TREE_INDENT } from '../artifact-editor/pageTree'
import { spaceReaderHref } from './model'
import { KEYS, type ArtifactDetailApi, type PageSource, type SpacePage } from './api'

const HTML_EDIT_UNAVAILABLE =
  'HTML Page editing is disabled. Ask an admin to enable it, then reopen this Page.'

type Draft = {
  id?: string
  title: string
  markdown: string
  html: string
  format: 'markdown' | 'html'
  base?: number
}

function PageDraft({
  initial,
  readerEnabled,
  busy,
  error,
  onSave,
  onCancel,
}: {
  initial: Draft
  readerEnabled: boolean
  busy: boolean
  error?: string
  onSave: (draft: Draft) => void
  onCancel: () => void
}) {
  const forms = useFormSections()
  const titleId = useId()
  const bodyId = useId()
  const [draft, setDraft] = useState(initial)
  const [discard, setDiscard] = useState(false)
  const updateHtml = useCallback((values: FormValues) => {
    const html = String(values.html ?? '')
    setDraft((current) => (current.html === html ? current : { ...current, html }))
  }, [])
  const htmlEditingUnavailable =
    !readerEnabled && (initial.format === 'html' || draft.format === 'html')
  const dirty =
    draft.title !== initial.title ||
    draft.markdown !== initial.markdown ||
    draft.html !== initial.html ||
    draft.format !== initial.format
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
              disabled={busy}
              disabledReason={
                htmlEditingUnavailable
                  ? 'HTML pages can be edited only when the reader is on.'
                  : !draft.title.trim()
                    ? 'Enter a title.'
                    : !draft.markdown.trim() || (draft.format === 'html' && !draft.html.trim())
                      ? 'Write the page content first.'
                      : undefined
              }
              onClick={() => !htmlEditingUnavailable && onSave(draft)}
            >
              {busy ? 'Publishing…' : 'Publish page'}
            </Button>
          </>
        }
      >
        {htmlEditingUnavailable && <Note tone="neutral">{HTML_EDIT_UNAVAILABLE}</Note>}
        {readerEnabled && (
          <FormGroup>
            <Label htmlFor={`${bodyId}-format`}>Content format</Label>
            <Select
              id={`${bodyId}-format`}
              value={draft.format}
              disabled={busy}
              items={[
                { value: 'markdown', label: 'Markdown' },
                { value: 'html', label: 'HTML' },
              ]}
              onValueChange={(format) => {
                if (format === 'markdown' || format === 'html')
                  setDraft((current) => ({ ...current, format }))
              }}
            />
          </FormGroup>
        )}
        <FormGroup>
          <Label htmlFor={titleId}>Title</Label>
          <TextInput
            id={titleId}
            disabled={busy || htmlEditingUnavailable}
            value={draft.title}
            maxLength={500}
            onValueChange={(title) => setDraft((current) => ({ ...current, title }))}
          />
        </FormGroup>
        {draft.format === 'html' &&
          readerEnabled &&
          forms.body(
            {
              id: `${bodyId}-html`,
              title: 'HTML source',
              fields: [
                {
                  kind: 'code',
                  name: 'html',
                  label: 'HTML source',
                  mode: 'text/plain',
                  inputLocked: busy,
                },
              ],
              values: { html: draft.html },
              hideSubmit: true,
              onValuesChange: updateHtml,
              onSubmit: async () => {},
            },
            initial.id ?? 'new-page',
          )}
        <FormGroup>
          <Label htmlFor={bodyId}>
            {draft.format === 'html' ? 'Markdown companion for agents' : 'Markdown'}
          </Label>
          <Textarea
            id={bodyId}
            disabled={busy || htmlEditingUnavailable}
            minRows={18}
            value={draft.markdown}
            onValueChange={(markdown) => setDraft((current) => ({ ...current, markdown }))}
          />
        </FormGroup>
        {draft.format === 'html' && (
          <Note tone="neutral">
            Provide meaningful Markdown describing this Page for agents. The HTML runs only on the
            reader host. Page content shares this artifact’s access; artifact live-data helpers are
            not available in Pages.
          </Note>
        )}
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
  pageVersion,
  canEdit,
  editorEnabled,
  readerEnabled,
  readerHref,
  onClose,
  onEdit,
}: {
  client: ArtifactDetailApi
  artifactId: string
  page: SpacePage
  pageVersion?: number
  canEdit: boolean
  editorEnabled: boolean
  readerEnabled: boolean
  readerHref: (url: string | null | undefined) => string | null | undefined
  onClose: () => void
  onEdit: (draft: Draft) => void
}) {
  const [version, setVersion] = useState<number | undefined>()
  const [search, setSearch] = useState('')
  const openInEditor = useMutation({
    mutationFn: () => client.openEditor(artifactId, page.id),
    onSuccess: (copy) => {
      window.location.assign(`/artifacts/edit/${encodeURIComponent(copy.id)}`)
    },
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const content = useQuery({
    queryKey: ['artifact-detail', artifactId, 'page-content', page.id, version, readerEnabled],
    enabled: canEdit || !readerEnabled,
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
      let html = ''
      if (readerEnabled && first.source_type === 'html') {
        const source = await client.readPage(artifactId, page.id, first.version, 0, 'source_html')
        if (source.version !== first.version || source.offset !== 0)
          throw new Error('The page changed while loading. Open it again.')
        html = source.content
        let offset = source.next_offset
        while (offset !== null && offset !== undefined) {
          const part = await client.readPage(
            artifactId,
            page.id,
            first.version,
            offset,
            'source_html',
          )
          if (
            part.version !== first.version ||
            part.sha256 !== source.sha256 ||
            part.offset !== offset ||
            (part.next_offset !== null &&
              part.next_offset !== undefined &&
              part.next_offset <= offset)
          )
            throw new Error('The page changed while loading. Open it again.')
          html += part.content
          offset = part.next_offset
        }
      }
      return { ...first, content: text, html }
    },
  })
  const history = useQuery({
    queryKey: ['artifact-detail', artifactId, 'page-versions', page.id],
    queryFn: () => client.pageVersions(artifactId, page.id),
  })
  const htmlEditingUnavailable = !readerEnabled && content.data?.source_type === 'html'
  const viaEditor = editorEnabled && page.source_type === 'markdown' && version === undefined
  const openUrl = pageVersion
    ? history.data?.find((row) => row.number === pageVersion)?.reader_url
    : page.reader_url
  return (
    <DialogShell
      open
      size="large"
      title={page.title}
      onDismiss={onClose}
      actions={
        <>
          {readerEnabled && openUrl && (
            <Button asChild variant="primary">
              <AppLink
                href={readerHref(openUrl) ?? openUrl}
                target="_blank"
                rel="noopener noreferrer"
              >
                {pageVersion ? `Open Page v${pageVersion} ↗` : 'Open Page ↗'}
              </AppLink>
            </Button>
          )}
          <Button variant="invisible" onClick={onClose}>
            Close
          </Button>
          {canEdit && viaEditor && (
            <Button
              variant="secondary"
              disabled={openInEditor.isPending}
              onClick={() => openInEditor.mutate()}
            >
              {openInEditor.isPending ? 'Opening…' : 'Edit in editor'}
            </Button>
          )}
          {canEdit && content.data && version === undefined && (
            <Button
              variant={viaEditor ? 'invisible' : 'secondary'}
              disabledReason={
                htmlEditingUnavailable
                  ? 'HTML pages can be edited only when the reader is on.'
                  : undefined
              }
              onClick={() =>
                content.data &&
                !htmlEditingUnavailable &&
                onEdit({
                  id: page.id,
                  title: page.title,
                  markdown: content.data.content,
                  html: content.data.html,
                  format: content.data.source_type === 'html' ? 'html' : 'markdown',
                  base: content.data.version,
                })
              }
            >
              {viaEditor ? 'Edit as text' : 'Edit page'}
            </Button>
          )}
        </>
      }
    >
      {readerEnabled ? (
        <Note tone="neutral">
          Read this Page on the reader host. Editing uses the current Page version, even when you
          opened an older version.
        </Note>
      ) : content.isPending ? (
        <StateView state="loading" message="Loading page" />
      ) : content.error ? (
        <Note tone="danger">{content.error.message}</Note>
      ) : (
        content.data && <ProseBlock source={content.data.content} />
      )}
      {canEdit && htmlEditingUnavailable && <Note tone="neutral">{HTML_EDIT_UNAVAILABLE}</Note>}
      {openInEditor.isError && (
        <Note tone="danger" action={{ label: 'Retry', onClick: () => openInEditor.mutate() }}>
          Could not open the editor. Try again, or edit the page as text.
        </Note>
      )}
      {!readerEnabled && version !== undefined && (
        <Button variant="secondary" onClick={() => setVersion(undefined)}>
          Show current version
        </Button>
      )}
      {readerEnabled && pageVersion && history.isSuccess && !openUrl && (
        <Note tone="neutral">
          This Page version is unavailable. Choose an available version from Page history.
        </Note>
      )}
      {readerEnabled && canEdit && content.isPending && (
        <StateView state="loading" message="Loading Page source for editing" />
      )}
      {readerEnabled && content.error && (
        <Note tone="danger">
          Could not load the Page source. Close and reopen to try again. {content.error.message}
        </Note>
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
            {
              id: 'version',
              header: 'Version',
              cell: (row) =>
                readerEnabled && row.reader_url ? (
                  <AppLink
                    href={readerHref(row.reader_url) ?? row.reader_url}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    v{row.number}
                  </AppLink>
                ) : (
                  `v${row.number}`
                ),
            },
            {
              id: 'date',
              header: 'Published',
              cell: (row) => <Timestamp value={row.finalized_at ?? null} />,
            },
            { id: 'note', header: 'Note', cell: (row) => row.note ?? '—' },
          ],
          onRowActivate: readerEnabled ? undefined : (row) => setVersion(row.number),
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
  pageVersion,
  readerEnabled,
  treeEnabled = false,
  readerUrl,
  spacePath,
  viewHints,
  onSelectPage,
}: {
  client: ArtifactDetailApi
  artifactId: string
  canEdit: boolean
  pageId?: string
  pageVersion?: number
  readerEnabled: boolean
  treeEnabled?: boolean
  readerUrl?: string | null
  spacePath: string[]
  viewHints: Record<string, string>
  onSelectPage: (pageId: string | undefined) => void
}) {
  const readerHref = (url: string | null | undefined) =>
    spaceReaderHref(url, readerUrl, spacePath.at(-1), spacePath, viewHints)
  const cache = useQueryClient()
  const webEditor = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.web_editor === true
  const [search, setSearch] = useState('')
  const [draft, setDraft] = useState<Draft | null>(null)
  const [removing, setRemoving] = useState<SpacePage | null>(null)
  const editPage = useMutation({
    mutationFn: (pageId: string) => client.openEditor(artifactId, pageId),
    onSuccess: (copy) => {
      window.location.assign(`/artifacts/edit/${encodeURIComponent(copy.id)}`)
    },
    onError: () => toast.error('Could not open the editor. Try again, or edit the page as text.'),
    meta: { success: { inPlace: true } },
  })
  const pages = useQuery({
    queryKey: ['artifact-detail', artifactId, 'pages', canEdit],
    queryFn: async () =>
      (await client.pages(artifactId, canEdit)).filter((page) => page.id !== 'home'),
  })
  const depths = treeEnabled ? pageDepths(pages.data ?? []) : null
  const selected = pages.data?.find((page) => page.id === pageId && !page.trashed_at)
  const refresh = () => {
    void cache.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
  }
  const save = useMutation({
    mutationFn: (value: Draft) => {
      if (value.format === 'html' && !readerEnabled) throw new Error(HTML_EDIT_UNAVAILABLE)
      const source: PageSource =
        value.format === 'html'
          ? { title: value.title.trim(), html: value.html, markdown_source: value.markdown }
          : { title: value.title.trim(), markdown: value.markdown }
      return value.id && value.base
        ? client.publishPage(artifactId, value.id, { ...source, base_version: value.base })
        : client.createPage(artifactId, source)
    },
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
        Pages are additional documents inside this artifact and share its access. To link
        independent documents with their own addresses and permissions, use Spaces.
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
                setDraft({ title: '', markdown: '', html: '', format: 'markdown' })
              }}
            >
              New page
            </Button>
          )
        }
        empty={
          canEdit
            ? 'No Pages yet. Create a Page within this artifact.'
            : 'No Pages yet. An editor can add a Page here.'
        }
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
              header: 'Page',
              cell: (row) => {
                const title =
                  readerEnabled && !row.trashed_at && row.reader_url ? (
                    <TitleCell
                      href={readerHref(row.reader_url) ?? row.reader_url}
                      title={row.title}
                    />
                  ) : (
                    row.title
                  )
                const depth = depths?.get(row.id) ?? 0
                return depth > 0 ? (
                  <span style={{ display: 'block', paddingInlineStart: depth * TREE_INDENT }}>
                    {title}
                  </span>
                ) : (
                  title
                )
              },
            },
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
            if (row.trashed_at) return
            const href = readerEnabled ? readerHref(row.reader_url) : null
            if (href) window.open(href, '_blank', 'noopener,noreferrer')
            else onSelectPage(row.id)
          },
          rowActions: {
            quick: (row) => {
              const editPending = editPage.isPending && editPage.variables === row.id
              return canEdit && !row.trashed_at && webEditor && row.source_type === 'markdown' ? (
                <IconButton
                  label={`Edit ${row.title}`}
                  variant="invisible"
                  size="icon-sm"
                  disabled={editPending}
                  onClick={() => editPage.mutate(row.id)}
                >
                  <Pencil aria-hidden size={16} />
                </IconButton>
              ) : null
            },
            menu: (row) =>
              canEdit
                ? [
                    ...(!row.trashed_at
                      ? [
                          { label: 'Manage Page', onSelect: () => onSelectPage(row.id) },
                          { label: 'Edit as text', onSelect: () => onSelectPage(row.id) },
                        ]
                      : []),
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
          pageVersion={pageVersion}
          canEdit={canEdit}
          editorEnabled={canEdit && webEditor}
          readerEnabled={readerEnabled}
          readerHref={readerHref}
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
          readerEnabled={readerEnabled}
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
