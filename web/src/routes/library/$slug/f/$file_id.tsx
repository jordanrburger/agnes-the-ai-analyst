import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { detailBackFor } from '../../../../bootstrap'
import { humanError } from '../../../../api/errorMessages'
import {
  AppLink,
  chatHref,
  ConfirmAction,
  DetailPage,
  type OverflowMenuItem,
} from '../../../../patterns'
import { StateView } from '../../../../patterns/StateView'
import { toast } from '../../../../patterns/toast'
import { FilePreviewDialog } from '../../../../features/chat/FilePreviewDialog'
import { ShareDialog } from '../../../../features/share-dialog/ShareDialog'
import { fileApi } from '../../../../features/library-file/api'
import { headerActions } from '../../../../features/library-file/headerActions'
import { PublishDialog } from '../../../../features/library-file/PublishDialog'
import { asideSections, mainSections } from '../../../../features/library-file/sections'
import type { FilePage } from '../../../../features/library-file/types'
import {
  askPrompt,
  formatLine,
  shareDialogNote,
  subtitle,
} from '../../../../features/library-file/words'

const FALLBACK_BACK = { href: '/library?section=files', label: 'Library' }

const withOpen = (href: string, collectionId: string) =>
  `${href}${href.includes('?') ? '&' : '?'}open=${encodeURIComponent(collectionId)}`

const validateSearch = (raw: Record<string, unknown>): { from?: string } =>
  typeof raw.from === 'string' && raw.from !== '' ? { from: raw.from } : {}

export const Route = createFileRoute('/library/$slug/f/$file_id')({
  validateSearch,
  component: FileRoute,
})

function FileRoute() {
  const { slug, file_id: fileId } = Route.useParams()
  const { from } = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => fileApi(api), [api])
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const canChat = bootstrap.user.can_chat === true

  const query = useQuery({
    queryKey: ['library-file', slug, fileId],
    queryFn: () => client.page(slug, fileId),
  })
  const graph = useQuery({
    queryKey: ['library-file', slug, fileId, 'graph'],
    queryFn: () => client.graph(slug, fileId),
    enabled: query.data?.graph_available === true,
    retry: false,
    meta: { errorShownInline: true },
  })

  const [previewing, setPreviewing] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [deleting, setDeleting] = useState(false)

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.filename} — ${query.data.collection_name} — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const remove = useMutation({
    mutationFn: (file: FilePage) => client.remove(file.collection_id, file.id),
    onSuccess: (_data, file) => {
      window.location.assign(`/library/${encodeURIComponent(file.collection_slug)}`)
    },
    onError: (error: Error) => {
      setDeleting(false)
      toast(humanError(error) || 'Could not delete this file', 'error')
    },
  })

  const publish = useMutation({
    mutationFn: (args: { file: FilePage; body: Parameters<typeof client.publish>[2] }) =>
      client.publish(args.file.collection_id, args.file.id, args.body),
    onSuccess: async (artifact) => {
      setPublishing(false)
      const link = artifact.url ?? ''
      toast(link ? `Published — ${link}` : 'Published to your Artifacts', 'success')
      if (link && navigator.clipboard)
        await navigator.clipboard.writeText(link).catch(() => undefined)
    },
    onError: (error: Error) => toast(humanError(error) || 'Could not publish.', 'error'),
  })

  const library = detailBackFor(bootstrap, `/library/${slug}/f/${fileId}`) ?? FALLBACK_BACK
  const trail = (file: FilePage) => {
    const libraryCrumb = { href: withOpen(library.href, file.collection_id), label: library.label }
    const collectionCrumb = {
      href: `/library/${encodeURIComponent(file.collection_slug)}`,
      label: file.collection_name,
    }
    return from === 'library'
      ? { back: libraryCrumb, crumbs: [collectionCrumb] }
      : { back: collectionCrumb, crumbs: [libraryCrumb] }
  }

  const menu = (file: FilePage): OverflowMenuItem[] => [
    ...(canChat ? [{ label: `Ask ${brand}`, href: chatHref(askPrompt(file)) }] : []),
    ...(file.source_url
      ? [{ label: 'Open in source', href: file.source_url, external: true }]
      : []),
    ...(file.publishable ? [{ label: 'Publish', onSelect: () => setPublishing(true) }] : []),
    ...(file.can_delete
      ? [{ label: 'Delete file', danger: true, onSelect: () => setDeleting(true) }]
      : []),
  ]

  const page = query.data

  return (
    <DetailPage<FilePage>
      query={query}
      header={(file) => ({
        eyebrow: 'File',
        title: file.filename,
        subtitle: (
          <>
            {subtitle(file)}
            <span className="tw:block">{formatLine(file)}</span>
            {file.created_at && (
              <span className="tw:block">Added {file.created_at.slice(0, 10)}</span>
            )}
          </>
        ),
        ...trail(file),
        kind: 'doc',
        ...headerActions(file, () => setPreviewing(true)),
        menu: menu(file),
      })}
      sections={(file) =>
        mainSections(file, { brand, graph: graph.data, graphPending: graph.isPending })
      }
      aside={(file) => asideSections(file, () => setSharing(true))}
      stickyAside
      loading="Loading file…"
      failed={<StateView state="failed" message="Failed to load this file." />}
      notFound={<StateView state="not_found" message="This file no longer exists." />}
    >
      {page && previewing && (
        <FilePreviewDialog
          target={{
            previewUrl: `/api/collections/${encodeURIComponent(page.collection_id)}/files/${encodeURIComponent(page.id)}/preview`,
            filename: page.filename,
            sizeLabel: page.size_label ?? undefined,
            downloadHref: page.download_href ?? undefined,
            downloadName: page.filename,
          }}
          onClose={() => setPreviewing(false)}
        />
      )}
      {page && sharing && (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'corpus_file',
            resourceId: page.id,
            title: page.filename,
            note: shareDialogNote(page),
          }}
          onClose={() => setSharing(false)}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            setSharing(false)
            void query.refetch()
          }}
        />
      )}
      {page && publishing && (
        <PublishDialog
          client={client}
          filename={page.filename}
          publicLinks={page.public_links}
          busy={publish.isPending}
          onCancel={() => setPublishing(false)}
          onPublish={(body) => publish.mutate({ file: page, body })}
        />
      )}
      {page && (
        <ConfirmAction
          open={deleting}
          title={`Delete “${page.filename}”?`}
          body="It stops being searchable immediately, and this cannot be undone."
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={remove.isPending}
          tone="danger"
          onCancel={() => setDeleting(false)}
          onConfirm={() => remove.mutate(page)}
        />
      )}
    </DetailPage>
  )
}
