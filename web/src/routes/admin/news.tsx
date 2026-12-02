import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { sectionTabsFor } from '../../bootstrap'
import { ConfirmAction, IndexPage, Note, SectionTabs, Timestamp } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import {
  adminNewsApi,
  type NewsDraftInput,
  type NewsVersionSummary,
} from '../../features/admin-news/api'
import { searchText, VERSION_COLUMNS, versionRowActions } from '../../features/admin-news/columns'
import { DraftPanel } from '../../features/admin-news/DraftPanel'
import { humanError } from '../../api/errorMessages'
import { useValidatedSearch } from '../../useValidatedSearch'

const QUERY_KEY = ['admin-news'] as const

function validateSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}

export const Route = createFileRoute('/admin/news')({
  validateSearch,
  component: AdminNewsRoute,
})

function AdminNewsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminNewsApi(api), [api])
  const queryClient = useQueryClient()
  const forms = useFormSections()

  const navigate = Route.useNavigate()
  const filter = useValidatedSearch(Route).q ?? ''
  const setFilter = (value: string) =>
    void navigate({ search: value ? { q: value } : {}, replace: true })
  const [editing, setEditing] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [unpublishing, setUnpublishing] = useState<NewsVersionSummary | null>(null)

  useEffect(() => {
    document.title = `News editor — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const current = useQuery({ queryKey: [...QUERY_KEY, 'current'], queryFn: client.current })
  const draft = useQuery({ queryKey: [...QUERY_KEY, 'draft'], queryFn: client.draft })
  const versions = useQuery({ queryKey: [...QUERY_KEY, 'versions'], queryFn: client.versions })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })
  const draftVersion = draft.data?.version ?? 0

  const save = useMutation({
    mutationFn: (input: NewsDraftInput) => client.saveDraft(input, draftVersion),
    onSuccess: (saved) => {
      toast(`Draft v${saved.version} saved`, 'success')
      queryClient.setQueryData([...QUERY_KEY, 'draft'], saved)
      return invalidate()
    },
    onError: (e: Error) => toast('Save failed: ' + humanError(e), 'error'),
  })

  const publish = useMutation({
    mutationFn: () => client.publish(draftVersion),
    onSuccess: (published) => {
      toast(`Version ${published.version} published`, 'success')
      setPublishing(false)
      setEditing(false)
      return invalidate()
    },
    onError: (e: Error) => toast('Publish failed: ' + humanError(e), 'error'),
  })

  const unpublish = useMutation({
    mutationFn: (v: NewsVersionSummary) => client.unpublish(v.version),
    onSuccess: (_r, v) => {
      toast(`Version ${v.version} unpublished`, 'success')
      setUnpublishing(null)
      return invalidate()
    },
    onError: (e: Error) => toast('Unpublish failed: ' + humanError(e), 'error'),
  })

  const tabs = sectionTabsFor(bootstrap, '/admin/news')
  const live = current.data

  return (
    <IndexPage<NewsVersionSummary>
      header={{
        eyebrow: 'Server',
        title: 'News editor',
        subtitle: 'Compose the news intro shown at the bottom of /home.',
      }}
      tabs={tabs.length > 0 ? <SectionTabs items={tabs} /> : undefined}
      notice={
        current.isPending ? null : current.isError ? (
          <Note tone="warn" heading="Currently published">
            {'Could not load the published version: ' + humanError(current.error)}
          </Note>
        ) : live ? (
          <Note
            tone="neutral"
            heading="Currently published"
            action={{ label: 'View live at /news', href: '/news' }}
          >
            {`Version ${live.version} · published `}
            <Timestamp value={live.published_at} />
            {live.published_by ? ` by ${live.published_by}` : ''}
          </Note>
        ) : (
          <Note tone="neutral" heading="Currently published">
            No version published yet — write a draft and click Publish.
          </Note>
        )
      }
      primaryAction={{
        label: draft.data ? `Edit draft (v${draft.data.version})` : 'New draft',
        onClick: () => setEditing(true),
      }}
      query={{
        data: versions.data,
        isPending: versions.isPending,
        isError: versions.isError,
        error: versions.error,
      }}
      search={{
        label: 'Search versions',
        placeholder: 'Search by version, status, author or intro…',
        value: filter,
        onChange: setFilter,
        searchText,
      }}
      body={{
        columns: VERSION_COLUMNS,
        rowKey: (v) => v.id,
        rowActions: (v) => versionRowActions(v, setUnpublishing),
        pinnedActions: true,
        messages: {
          loading: 'Loading versions…',
          empty: { title: 'No versions yet', message: 'Write the first draft with New draft.' },
          nothingFound: `No versions match "${filter}"`,
          failed: versions.error ? 'Failed to load: ' + versions.error.message : undefined,
        },
      }}
    >
      <DraftPanel
        open={editing}
        onOpenChange={setEditing}
        draft={draft.data ?? null}
        draftLoaded={draft.data !== undefined}
        draftFailed={draft.data === undefined && draft.isError ? draft : null}
        client={client}
        forms={forms}
        onSave={(input) => save.mutateAsync(input)}
        onPublish={() => setPublishing(true)}
        lockEscape={publishing}
      />
      <ConfirmAction
        open={publishing}
        title="Publish this draft?"
        body="Publish the active draft? This makes it the version everyone sees on /home and /news."
        confirmLabel="Publish"
        busyLabel="Publishing…"
        busy={publish.isPending}
        onCancel={() => setPublishing(false)}
        onConfirm={() => publish.mutate()}
      />
      <ConfirmAction
        open={unpublishing !== null}
        title={`Unpublish version ${unpublishing?.version ?? ''}?`}
        body={`Unpublish version ${unpublishing?.version ?? ''}? /home and /news will fall back to the next-highest published version.`}
        confirmLabel="Unpublish"
        busyLabel="Unpublishing…"
        tone="danger"
        busy={unpublish.isPending}
        onCancel={() => setUnpublishing(null)}
        onConfirm={() => unpublishing && unpublish.mutate(unpublishing)}
      />
      {forms.guard}
    </IndexPage>
  )
}
