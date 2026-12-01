import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import { detailBackFor } from '../../../bootstrap'
import { humanError } from '../../../api/errorMessages'
import {
  chatHref,
  ConfirmAction,
  DetailPage,
  LoadFailed,
  type OverflowMenuItem,
} from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { flashToast, toast } from '../../../patterns/toast'
import { FilePreviewDialog } from '../../../features/chat/FilePreviewDialog'
import { ShareDialog } from '../../../features/share-dialog/ShareDialog'
import { collectionApi } from '../../../features/library-collection/api'
import { AddFilesButton } from '../../../features/library-collection/AddFilesButton'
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
  filesCount,
  clashConfirm,
  clashes,
  clashMessage,
  clashTitle,
  folderName,
  noun,
  pageTitle,
  reopenIn,
  sameNameTwice,
  uploadedMessage,
  type UploadTarget,
} from '../../../features/library-collection/words'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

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
  folder: text(raw.folder),
  files_page: positive(raw.files_page),
  facts_page: positive(raw.facts_page),
})

export const Route = createFileRoute('/library/$slug/')({
  validateSearch,
  component: CollectionRoute,
})

function CollectionRoute() {
  const { slug } = Route.useParams()
  const search = useValidatedSearch(Route)
  const selectedFolder = search.folder?.replace(/^\/+|\/+$/g, '') || undefined
  const navigate = useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => collectionApi(api), [api])
  const queryClient = useQueryClient()
  const brand = brandNames(bootstrap.instance).short
  const canChat = bootstrap.user.can_chat === true

  const queryKey = [
    'library-collection',
    slug,
    search.q,
    search.status,
    search.folder,
    search.files_page,
  ]
  const query = useQuery({
    queryKey,
    queryFn: () => client.page(slug, { ...search, folder: selectedFolder }),
    select: (page) =>
      search.folder && page.opens_as_file
        ? { ...page, opens_as_file: false, is_folder: true }
        : page,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[1] === slug ? previous : undefined,
  })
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

  const folderHref = (path: string) => {
    const qs = path ? `?${new URLSearchParams({ folder: path }).toString()}` : ''
    return `/library/${encodeURIComponent(slug)}${qs}`
  }

  const onSearch = (next: CollectionSearch) =>
    void navigate({
      to: '/library/$slug',
      params: { slug },
      search: {
        q: next.q,
        status: next.status,
        folder: search.folder,
      },
      replace: true,
    })

  const single = query.data?.single_file
  const sawMany = useRef<string | null>(null)
  if (query.data && !query.isPlaceholderData && query.data.files_total_all > 1)
    sawMany.current = slug
  const opensAsFile =
    query.data?.opens_as_file === true &&
    !query.isPlaceholderData &&
    sawMany.current !== slug &&
    single != null &&
    !search.q &&
    !search.status
  useEffect(() => {
    if (!opensAsFile || !single) return
    void navigate({
      to: '/library/$slug/f/$file_id',
      params: { slug, file_id: single.id },
      replace: true,
    })
  }, [opensAsFile, single, slug, navigate])

  const upload = useMutation({
    mutationFn: (target: UploadTarget) => client.upload(target.id, target.files, target.folder),
    onSuccess: (result, target) => {
      toast(uploadedMessage(target, result.rejected), 'success')
      return refresh()
    },
    onError: (error: Error) => toast(`Upload failed: ${humanError(error)}`, 'error'),
  })

  const removeCollection = useMutation({
    mutationFn: (id: string) => client.remove(id),
    onSuccess: () => {
      flashToast('Collection deleted.')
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
  const canUpload = (p: CollectionPage) => p.can_edit && !p.source_managed_by
  const [replacing, setReplacing] = useState<UploadTarget | null>(null)
  const uploadFolder = (p: CollectionPage): string =>
    search.q || search.status ? (selectedFolder ?? '') : (p.folder ?? '')
  const startUpload = async (p: CollectionPage, files: File[]): Promise<void> => {
    const folder = uploadFolder(p)
    const place = folder ? folderName(folder) : pageTitle(p)
    const twice = sameNameTwice(files)
    if (twice) {
      toast(`Two files are named “${twice}”. Add them one at a time.`, 'error')
      return
    }
    const here = await client.filesIn(p.slug, folder).catch(() => p.files)
    const target: UploadTarget = { id: p.id, files, folder, place, ...clashes(files, folder, here) }
    if (target.replaced.length || target.copies.length) {
      setReplacing(target)
      return
    }
    await upload.mutateAsync(target).then(
      () => undefined,
      () => undefined,
    )
  }

  const menu = (p: CollectionPage): OverflowMenuItem[] => [
    ...(p.can_share ? [{ label: 'Share…', onSelect: () => setSharing(true) }] : []),
    ...(p.can_manage && !p.source_managed_by
      ? [{ label: 'Edit details', onSelect: () => setEditing(true) }]
      : []),
    ...(p.can_manage
      ? [{ label: `Delete ${noun(p)}`, danger: true, onSelect: () => setDeleting(true) }]
      : []),
  ]

  const shown = opensAsFile ? { data: undefined, isPending: true, isError: false } : query

  return (
    <DetailPage<CollectionPage>
      query={shown}
      header={(p) => ({
        eyebrow: p.is_folder ? 'Folder' : 'Collection',
        title: pageTitle(p),
        subtitle: p.description ? (
          <>
            {p.description}
            <span className="tw:block">{filesCount(p.files_total_all)}</span>
          </>
        ) : (
          filesCount(p.files_total_all)
        ),
        back: { href: reopenIn(back.href, p.id), label: back.label },
        kind: 'collection',
        secondaryAction: canChat ? (
          <AskButton href={chatHref(askPrompt(p))} brand={brand} />
        ) : undefined,
        primaryAction: canUpload(p) ? (
          <AddFilesButton busy={upload.isPending} onFiles={(files) => void startUpload(p, files)} />
        ) : undefined,
        menu: menu(p),
      })}
      sections={(p) =>
        mainSections(p, {
          files: (
            <FilesBody
              page={p}
              q={search.q}
              searchedFrom={search.q && selectedFolder ? folderName(selectedFolder) : undefined}
              dropTarget={uploadFolder(p) ? folderName(uploadFolder(p)) : pageTitle(p)}
              client={client}
              queryKey={queryKey}
              busyFileId={busyFileId}
              folderHref={folderHref}
              onSearch={onSearch}
              onPreview={setPreview}
              onReingest={(file) => reingest.mutate({ id: p.id, fileId: file.id })}
              onDelete={setDoomedFile}
              canUpload={canUpload(p)}
              uploading={upload.isPending}
              onUpload={(files) => startUpload(p, files)}
            />
          ),
          facts: facts.data,
          factsPending: facts.isPending,
        })
      }
      aside={(p) => asideSections(p, { onShare: () => setSharing(true) })}
      stickyAside
      loading="Loading collection…"
      failed={<LoadFailed what="this collection" query={query} />}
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
      {replacing && (
        <ConfirmAction
          open
          title={clashTitle(replacing)}
          body={clashMessage(replacing)}
          confirmLabel={clashConfirm(replacing)}
          busyLabel="Uploading…"
          busy={upload.isPending}
          onCancel={() => setReplacing(null)}
          onConfirm={() => upload.mutate(replacing, { onSettled: () => setReplacing(null) })}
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
