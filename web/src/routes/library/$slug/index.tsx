import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { humanError } from '../../../api/errorMessages'
import { chatHref, ConfirmAction, DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { toast } from '../../../patterns/toast'
import { FilePreviewDialog } from '../../../features/chat/FilePreviewDialog'
import { ShareDialog } from '../../../features/share-dialog/ShareDialog'
import { collectionApi } from '../../../features/library-collection/api'
import { AskButton } from '../../../features/library-collection/AskButton'
import { EditDetailsDialog } from '../../../features/library-collection/EditDetailsDialog'
import { FilesBody } from '../../../features/library-collection/FilesBody'
import { asideSections, mainSections } from '../../../features/library-collection/sections'
import type {
  CollectionFile,
  CollectionPage,
  CollectionSearch,
} from '../../../features/library-collection/types'
import {
  askPrompt,
  deleteCollectionMessage,
  deleteFileMessage,
  headerMeta,
  isSingle,
  pageDescription,
  pageTitle,
} from '../../../features/library-collection/words'

const FALLBACK_BACK = { href: '/library', label: 'Library' }

const positive = (raw: unknown): number | undefined => {
  const n = typeof raw === 'number' ? raw : typeof raw === 'string' ? Number(raw) : NaN
  return Number.isInteger(n) && n > 1 ? n : undefined
}

const text = (raw: unknown): string | undefined =>
  typeof raw === 'string' && raw.trim() !== '' ? raw : undefined

const validateSearch = (raw: Record<string, unknown>): CollectionSearch => ({
  q: text(raw.q),
  status: text(raw.status),
  files_page: positive(raw.files_page),
  facts_page: positive(raw.facts_page),
})

export const Route = createFileRoute('/library/$slug/')({
  validateSearch,
  component: CollectionRoute,
})

function CollectionRoute() {
  const { slug } = Route.useParams()
  const search = Route.useSearch()
  const navigate = useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => collectionApi(api), [api])
  const queryClient = useQueryClient()
  const brand = bootstrap.instance.brand_short || bootstrap.instance.brand || 'Agnes'
  const canChat = bootstrap.user.can_chat === true

  const queryKey = ['library-collection', slug, search.q, search.status, search.files_page]
  const query = useQuery({ queryKey, queryFn: () => client.page(slug, search) })
  const facts = useQuery({
    queryKey: ['library-collection', slug, 'facts', search.facts_page],
    queryFn: () => client.facts(slug, search.facts_page),
    enabled: query.data?.facts_available === true,
    retry: false,
    meta: { errorShownInline: true },
  })

  const [preview, setPreview] = useState<CollectionFile | null>(null)
  const [editing, setEditing] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [doomedFile, setDoomedFile] = useState<CollectionFile | null>(null)
  const [busyFileId, setBusyFileId] = useState<string | null>(null)

  useEffect(() => {
    if (query.data) {
      document.title = `${pageTitle(query.data)} — Library — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['library-collection', slug] })

  const searchHref = (next: CollectionSearch) => {
    const params = new URLSearchParams()
    if (next.q) params.set('q', next.q)
    if (next.status) params.set('status', next.status)
    if (search.facts_page) params.set('facts_page', String(search.facts_page))
    const qs = params.toString()
    return `/library/${encodeURIComponent(slug)}${qs ? `?${qs}` : ''}#files-section`
  }

  const onSearch = (next: CollectionSearch) =>
    void navigate({
      to: '/library/$slug',
      params: { slug },
      search: { q: next.q, status: next.status, facts_page: search.facts_page },
    })

  const upload = useMutation({
    mutationFn: (page: { id: string; files: File[] }) => client.upload(page.id, page.files),
    onSuccess: (result) => {
      toast(result.rejected ? 'Uploaded, some files were rejected' : 'Uploaded', 'success')
      return refresh()
    },
    onError: (error: Error) => toast(`Upload failed: ${humanError(error)}`, 'error'),
  })

  const removeCollection = useMutation({
    mutationFn: (id: string) => client.remove(id),
    onSuccess: () => {
      window.location.assign('/library')
    },
    onError: (error: Error) => {
      setDeleting(false)
      toast(humanError(error) || 'Could not delete this collection', 'error')
    },
  })

  const removeFile = useMutation({
    mutationFn: (target: { id: string; fileId: string }) =>
      client.removeFile(target.id, target.fileId),
    onMutate: (target) => setBusyFileId(target.fileId),
    onSuccess: () => {
      setDoomedFile(null)
      toast('File deleted', 'success')
      return refresh()
    },
    onError: (error: Error) => toast(humanError(error) || 'Could not delete this file', 'error'),
    onSettled: () => setBusyFileId(null),
  })

  const reingest = useMutation({
    mutationFn: (target: { id: string; fileId: string }) =>
      client.reingest(target.id, target.fileId),
    onMutate: (target) => setBusyFileId(target.fileId),
    onSuccess: () => {
      toast('Re-ingest started', 'success')
      return refresh()
    },
    onError: (error: Error) => toast(`Re-ingest failed: ${humanError(error)}`, 'error'),
    onSettled: () => setBusyFileId(null),
  })

  const back = detailBackFor(bootstrap, `/library/${slug}`) ?? FALLBACK_BACK
  const page = query.data

  return (
    <DetailPage<CollectionPage>
      query={query}
      header={(p) => ({
        eyebrow: isSingle(p) ? 'File' : 'Collection',
        title: pageTitle(p),
        subtitle: (
          <>
            {pageDescription(p)}
            <span className="tw:block">{headerMeta(p)}</span>
          </>
        ),
        back,
        kind: isSingle(p) ? 'doc' : 'collection',
        secondaryAction: canChat ? (
          <AskButton href={chatHref(askPrompt(p))} brand={brand} />
        ) : undefined,
      })}
      sections={(p) =>
        mainSections(p, {
          files: (
            <FilesBody
              key={`${p.q}|${p.status}`}
              page={p}
              client={client}
              queryKey={queryKey}
              busyFileId={busyFileId}
              searchHref={searchHref}
              onSearch={onSearch}
              onPreview={setPreview}
              onReingest={(file) => reingest.mutate({ id: p.id, fileId: file.id })}
              onDelete={setDoomedFile}
            />
          ),
          facts: facts.data,
          factsPending: facts.isPending,
          uploading: upload.isPending,
          onUpload: (files) => upload.mutateAsync({ id: p.id, files }).then(() => undefined),
        })
      }
      aside={(p) =>
        asideSections(p, {
          brand,
          onShare: () => setSharing(true),
          onEdit: () => setEditing(true),
          onDelete: () => setDeleting(true),
        })
      }
      stickyAside
      loading="Loading collection…"
      failed={<StateView state="failed" message="Failed to load this collection." />}
      notFound={<StateView state="not_found" message="This collection no longer exists." />}
    >
      {page && preview && (
        <FilePreviewDialog
          target={{
            previewUrl: `/api/collections/${encodeURIComponent(page.id)}/files/${encodeURIComponent(preview.id)}/preview`,
            filename: preview.filename,
            sizeLabel: preview.size_bytes ? preview.size_label : undefined,
            downloadHref: preview.download_href ?? undefined,
            downloadName: preview.filename,
          }}
          onClose={() => setPreview(null)}
        />
      )}
      {page && editing && (
        <EditDetailsDialog
          page={page}
          onClose={() => setEditing(false)}
          onSave={async (body) => {
            await client.update(page.id, body)
            toast('Changes saved', 'success')
            await refresh()
          }}
        />
      )}
      {page && sharing && (
        <ShareDialog
          api={api}
          request={{ resourceType: 'collection', resourceId: page.id, title: pageTitle(page) }}
          onClose={() => setSharing(false)}
          onDeclinesSeen={() => undefined}
          onSaved={() => {
            setSharing(false)
            void refresh()
          }}
        />
      )}
      {page && (
        <ConfirmAction
          open={deleting}
          title={`Delete “${pageTitle(page)}”?`}
          body={deleteCollectionMessage(page)}
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={removeCollection.isPending}
          tone="danger"
          onCancel={() => setDeleting(false)}
          onConfirm={() => removeCollection.mutate(page.id)}
        />
      )}
      {page && (
        <ConfirmAction
          open={doomedFile !== null}
          title={`Delete “${doomedFile?.filename ?? 'this file'}”?`}
          body={deleteFileMessage}
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={removeFile.isPending}
          tone="danger"
          onCancel={() => setDoomedFile(null)}
          onConfirm={() => doomedFile && removeFile.mutate({ id: page.id, fileId: doomedFile.id })}
        />
      )}
    </DetailPage>
  )
}
