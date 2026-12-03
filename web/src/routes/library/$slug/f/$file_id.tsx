import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { detailBackFor } from '../../../../bootstrap'
import { humanError } from '../../../../api/errorMessages'
import {
  chatHref,
  ConfirmAction,
  DetailPage,
  LoadFailed,
  Note,
  type OverflowMenuItem,
} from '../../../../patterns'
import { StateView } from '../../../../patterns/StateView'
import { flashToast, toast } from '../../../../patterns/toast'
import { copyText, publishedText } from '../../../../patterns/useCopy'
import { FilePreviewDialog } from '../../../../features/chat/FilePreviewDialog'
import { ShareDialog } from '../../../../features/share-dialog/ShareDialog'
import { AskButton } from '../../../../features/library-collection/AskButton'
import { collectionApi } from '../../../../features/library-collection/api'
import { pickFiles } from '../../../../features/library-collection/pickFiles'
import { reopenIn } from '../../../../features/library-collection/words'
import { EditDetailsDialog } from '../../../../features/library-collection/EditDetailsDialog'
import { fileApi } from '../../../../features/library-file/api'
import { headerActions } from '../../../../features/library-file/headerActions'
import { PublishDialog } from '../../../../features/library-file/PublishDialog'
import {
  asideSections,
  collectionHref,
  mainSections,
} from '../../../../features/library-file/sections'
import type { FilePage } from '../../../../features/library-file/types'
import {
  askPrompt,
  canReingest,
  formatLine,
  indexingProse,
  pageTitle,
  shareDialogNote,
} from '../../../../features/library-file/words'
import { brandNames } from '../../../../brand'

const FALLBACK_BACK = { href: '/library?section=files', label: 'Library' }

const validateSearch = (raw: Record<string, unknown>): { from?: string } =>
  typeof raw.from === 'string' && raw.from !== '' ? { from: raw.from } : {}

export const Route = createFileRoute('/library/$slug/f/$file_id')({
  validateSearch,
  component: FileRoute,
})

function FileRoute() {
  const { slug, file_id: fileId } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const navigate = useNavigate()
  const client = useMemo(() => fileApi(api), [api])
  const collections = useMemo(() => collectionApi(api), [api])
  const brand = brandNames(bootstrap.instance).short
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
  const [sharing, setSharing] = useState<'file' | 'collection' | null>(null)
  const [editing, setEditing] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [deleting, setDeleting] = useState(false)

  useEffect(() => {
    if (query.data) {
      document.title = query.data.collection_single
        ? `${pageTitle(query.data)} — Library — ${bootstrap.instance.name}`
        : `${query.data.filename} — ${query.data.collection_name} — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const remove = useMutation({
    mutationFn: (file: FilePage) =>
      file.collection_single
        ? collections.remove(file.collection_id)
        : client.remove(file.collection_id, file.id),
    onSuccess: (_data, file) => {
      flashToast(file.collection_single ? 'Collection deleted.' : 'File deleted.')
      window.location.assign(
        file.collection_single
          ? '/library'
          : `/library/${encodeURIComponent(file.collection_slug)}`,
      )
    },
    onError: (error: Error) => {
      setDeleting(false)
      toast(humanError(error) || 'Could not delete this file', 'error')
    },
  })

  const reingest = useMutation({
    mutationFn: (file: FilePage) => collections.reingest(file.collection_id, file.id),
    onSuccess: () => {
      toast('Re-ingest started', 'success')
      return query.refetch()
    },
    onError: (error: Error) => toast(`Re-ingest failed: ${humanError(error)}`, 'error'),
  })

  const upload = useMutation({
    mutationFn: (args: { file: FilePage; files: File[] }) =>
      collections.upload(args.file.collection_id, args.files),
    onSuccess: (result, args) => {
      toast(
        result.rejected
          ? 'Uploaded, some files were rejected'
          : `Uploaded. ${args.file.collection_name} now holds more than one file.`,
        'success',
      )
      void navigate({ to: '/library/$slug', params: { slug: args.file.collection_slug } })
    },
    onError: (error: Error) => toast(`Upload failed: ${humanError(error)}`, 'error'),
  })

  const publish = useMutation({
    mutationFn: (args: { file: FilePage; body: Parameters<typeof client.publish>[2] }) =>
      client.publish(args.file.collection_id, args.file.id, args.body),
    onSuccess: async (artifact) => {
      setPublishing(false)
      const link = artifact.url ?? ''
      const copied = link ? await copyText(link, { copied: null, failed: null }) : false
      toast(publishedText(link, copied), 'success')
    },
    onError: (error: Error) => toast(humanError(error) || 'Could not publish.', 'error'),
  })

  const library = detailBackFor(bootstrap, `/library/${slug}/f/${fileId}`) ?? FALLBACK_BACK
  const trail = (file: FilePage) => {
    const back = { href: reopenIn(library.href, file.collection_id), label: library.label }
    if (file.collection_single) return { back }
    const skip = file.folder_root ? file.folder_root.split('/').length : 0
    const folders = file.folder_segments.slice(skip).map((name, index) => ({
      href: collectionHref(file, file.folder_segments.slice(0, skip + index + 1).join('/')),
      label: name,
    }))
    return {
      back,
      crumbs: [{ href: collectionHref(file), label: file.collection_name }, ...folders],
    }
  }

  const menu = (file: FilePage): OverflowMenuItem[] => [
    ...(file.collection_single && file.via_collection
      ? [{ label: 'Open containing folder', href: collectionHref(file, '/') }]
      : []),
    ...(file.source_url
      ? [{ label: 'Open in source', href: file.source_url, external: true }]
      : []),
    ...(file.can_share
      ? [
          {
            label: file.collection_single ? 'Share…' : 'Share this file on its own…',
            onSelect: () => setSharing(file.collection_single ? 'collection' : 'file'),
          },
        ]
      : []),
    ...(file.collection_single && file.can_delete
      ? [
          {
            label: 'Add files',
            onSelect: () => pickFiles((files) => upload.mutate({ file, files })),
          },
        ]
      : []),
    ...(file.collection_single && file.can_manage
      ? [{ label: 'Edit details', onSelect: () => setEditing(true) }]
      : []),
    ...(canReingest(file)
      ? [
          {
            label: 'Re-ingest',
            disabled: reingest.isPending,
            onSelect: () => reingest.mutate(file),
          },
        ]
      : []),
    ...(file.publishable ? [{ label: 'Publish', onSelect: () => setPublishing(true) }] : []),
    ...(file.can_delete || (file.collection_single && file.can_manage)
      ? [{ label: 'Delete file', danger: true, onSelect: () => setDeleting(true) }]
      : []),
  ]

  const page = query.data

  return (
    <DetailPage<FilePage>
      query={query}
      header={(file) => ({
        eyebrow: 'File',
        title: pageTitle(file),
        subtitle:
          file.collection_single && file.collection_description ? (
            <>
              {file.collection_description}
              <span className="tw:block">{formatLine(file)}</span>
            </>
          ) : (
            formatLine(file)
          ),
        ...trail(file),
        kind: 'doc',
        ...headerActions(
          file,
          canChat ? <AskButton href={chatHref(askPrompt(file))} brand={brand} /> : null,
        ),
        menu: menu(file),
      })}
      notes={(file) => {
        if (file.typing_note) return <Note tone="warn">{file.typing_note}</Note>
        if (file.processing_status === 'indexed') return null
        return (
          <Note tone={file.processing_status === 'rejected' ? 'danger' : 'warn'}>
            {indexingProse(file, brand)}
          </Note>
        )
      }}
      sections={(file) =>
        mainSections(file, {
          graph: graph.data,
          graphPending: graph.isPending,
          onFullScreen: () => setPreviewing(true),
        })
      }
      aside={(file) =>
        asideSections(file, {
          onShareCollection: () => setSharing('collection'),
          onShareFile: () => setSharing('file'),
        })
      }
      stickyAside
      loading="Loading file…"
      failed={<LoadFailed what="this file" query={query} />}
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
          request={
            sharing === 'collection'
              ? {
                  resourceType: 'collection',
                  resourceId: page.collection_id,
                  title: pageTitle(page),
                }
              : {
                  resourceType: 'corpus_file',
                  resourceId: page.id,
                  title: page.filename,
                  note: shareDialogNote(page),
                }
          }
          onClose={() => setSharing(null)}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            setSharing(null)
            void query.refetch()
          }}
        />
      )}
      {page && editing && (
        <EditDetailsDialog
          page={{
            name: page.collection_name,
            description: page.collection_description ?? null,
            slug: page.collection_slug,
          }}
          onClose={() => setEditing(false)}
          onSave={async (body) => {
            await collections.update(page.collection_id, body)
            toast('Collection details saved.', 'success')
            await query.refetch()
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
          body={
            page.collection_single
              ? `It’s the only file in ${page.collection_name}, so the collection goes too. It stops being searchable immediately, its text, stored copy and the graph claims taken from it are deleted, and this cannot be undone.`
              : 'It stops being searchable immediately, and this cannot be undone.'
          }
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
