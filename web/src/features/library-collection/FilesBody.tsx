import { Upload } from '@keboola/design/icons'
import { useEffect, useRef, useState, type DragEvent } from 'react'
import {
  AppLink,
  DebouncedSearchInput,
  FacetChips,
  FacetFilter,
  Pager,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { AddFiles } from './AddFiles'
import type { CollectionClient } from './api'
import { DocumentHits } from '../library/DocumentHits'
import { FileRow, fileHref } from './FileRow'
import { FolderReindex } from './FolderReindex'
import { FolderRow } from './FolderRow'
import type { CollectionFile, CollectionPage, CollectionSearch } from './types'
import { filesNotReady, isFileStatus, STATUS_LABEL } from './words'

export interface FilesBodyProps {
  page: CollectionPage
  q: string | undefined
  searchedFrom?: string
  dropTarget: string
  client: CollectionClient
  queryKey: readonly unknown[]
  busyFileId: string | null
  folderHref: (path: string) => string
  onSearch: (search: CollectionSearch) => void
  onPreview: (file: CollectionFile) => void
  onReingest: (file: CollectionFile) => void
  onDelete: (file: CollectionFile) => void
  canUpload: boolean
  uploading: boolean
  onUpload: (files: File[]) => Promise<void>
}

const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer.types).includes('Files')

const STATUS_FACET = 'status'

export const FilesBody = ({
  page,
  q,
  searchedFrom,
  dropTarget,
  client,
  queryKey,
  busyFileId,
  folderHref,
  onSearch,
  onPreview,
  onReingest,
  onDelete,
  canUpload,
  uploading,
  onUpload,
}: FilesBodyProps) => {
  const menu = useFacetMenu()
  const [dragging, setDragging] = useState(false)
  const status = page.status || undefined
  const counts = Object.fromEntries(page.status_counts.map((c) => [c.status, c.count]))
  const statusFacet: Facet<CollectionFile> = {
    key: STATUS_FACET,
    label: 'Status',
    values: (file) => [file.processing_status],
    options: page.status_counts.filter((c) => c.count > 0).map((c) => c.status),
    counts,
    single: true,
    display: (value) => (isFileStatus(value) ? STATUS_LABEL[value] : value),
  }
  const selection: FacetSelection = status ? { [STATUS_FACET]: [status] } : {}
  const onStatus = (next: FacetSelection) =>
    onSearch({ q, status: next[STATUS_FACET]?.[0] || undefined })
  const showStatus = filesNotReady(page) > 0 || status !== undefined
  const narrowed = q !== undefined || status !== undefined
  const browsing = page.folder !== null && page.folder !== undefined
  const trail = browsing ? folderTrail(page.folder_root, page.folder ?? '') : []
  const canDelete = page.can_edit && !page.source_managed_by
  const empty = page.files_total_all === 0
  const listRef = useRef<HTMLDivElement>(null)
  const openedFolder = useRef(page.folder)
  useEffect(() => {
    if (openedFolder.current === page.folder) return
    openedFolder.current = page.folder
    const list = listRef.current
    const target =
      list?.querySelector<HTMLElement>('[aria-current="page"]') ?? list?.querySelector('a')
    target?.focus()
  }, [page.folder])

  const dropProps = canUpload
    ? {
        onDragOver: (event: DragEvent) => {
          if (!hasFiles(event)) return
          event.preventDefault()
          setDragging(true)
        },
        onDragLeave: (event: DragEvent) => {
          if (event.currentTarget.contains(event.relatedTarget as Node | null)) return
          setDragging(false)
        },
        onDrop: (event: DragEvent) => {
          if (!hasFiles(event)) return
          event.preventDefault()
          setDragging(false)
          const files = Array.from(event.dataTransfer.files)
          if (files.length) void onUpload(files)
        },
      }
    : {}

  if (empty) {
    return canUpload ? (
      <AddFiles page={page} busy={uploading} onUpload={onUpload} />
    ) : (
      <StateView
        state="empty"
        message={
          page.source_managed_by
            ? `Nothing has arrived yet. Files come from the ${page.source_managed_by} connection.`
            : `Nothing here yet. Files appear when ${page.owner_name ?? 'the owner'} adds them.`
        }
      />
    )
  }

  return (
    <div ref={listRef} className="tw:relative tw:flex tw:flex-col tw:gap-3" {...dropProps}>
      <div className="fbar" role="group" aria-label="Search and filter files">
        <div className="fbar__search" role="search">
          <DebouncedSearchInput
            q={q}
            label="Search files"
            placeholder="Search files…"
            onCommit={(next) => onSearch({ q: next || undefined, status })}
          />
        </div>
        {showStatus && (
          <FacetFilter
            label="Filter files"
            facets={[statusFacet]}
            rows={page.files}
            selection={selection}
            onChange={onStatus}
            menu={menu}
            counts
          />
        )}
        {status && !q && (
          <span className="fbar__end">
            <span className="fbar__count" role="status" aria-live="polite">
              {page.files_total} of {page.files_total_all} files
            </span>
          </span>
        )}
      </div>
      {status && (
        <FacetChips
          facets={[statusFacet]}
          selection={selection}
          onChange={onStatus}
          onEdit={menu.openAt}
        />
      )}
      {trail.length > 0 && (
        <nav
          aria-label="Folder"
          className="tw:flex tw:flex-wrap tw:items-center tw:gap-1 tw:text-sm"
        >
          <AppLink href={folderHref('')}>{page.name || 'All files'}</AppLink>
          {trail.map((crumb, index) => (
            <span key={crumb.path} className="tw:inline-flex tw:items-center tw:gap-1">
              <span aria-hidden="true" className="tw:text-muted-foreground">
                /
              </span>
              {index === trail.length - 1 ? (
                <span aria-current="page" tabIndex={-1} className="tw:font-medium tw:outline-none">
                  {crumb.name}
                </span>
              ) : (
                <AppLink href={folderHref(crumb.path)}>{crumb.name}</AppLink>
              )}
            </span>
          ))}
        </nav>
      )}
      {page.folder_link_refused && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" role="note">
          This SharePoint link is not a folder of this collection that you can reindex.
        </p>
      )}
      {page.folder_reindex && (
        <FolderReindex
          key={page.folder_reindex.path}
          client={client}
          collectionId={page.id}
          panel={page.folder_reindex}
          queryKey={queryKey}
        />
      )}
      {q && searchedFrom && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" role="note">
          Searching all of {page.name || 'this collection'}, not only {searchedFrom}.
        </p>
      )}
      {q && (
        <h3 className="tw:m-0 tw:text-sm tw:font-semibold">
          File names{' '}
          <span className="tw:font-normal tw:text-muted-foreground">{page.files_total}</span>
        </h3>
      )}
      {q && page.files.length === 0 ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No file is named “{q}”.</p>
      ) : page.files.length === 0 && (page.subfolders ?? []).length === 0 ? (
        narrowed ? (
          <StateView
            state="nothing_found"
            message={q ? `No files named “${q}”.` : 'No files with this status.'}
          />
        ) : (
          <StateView
            state="empty"
            message="This folder is empty, or it moved."
            action={<AppLink href={folderHref('')}>Show all files</AppLink>}
          />
        )
      ) : (
        <>
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {(page.subfolders ?? []).map((folder) => (
              <li key={folder.path}>
                <FolderRow folder={folder} href={folderHref(folder.path)} />
              </li>
            ))}
            {page.files.map((file) => (
              <li key={file.id}>
                <FileRow
                  file={file}
                  slug={page.slug}
                  showFolder={!browsing}
                  canDelete={canDelete}
                  canReingest={
                    page.can_edit &&
                    ['rejected', 'needs_review', 'indexed'].includes(file.processing_status)
                  }
                  busy={busyFileId === file.id}
                  onPreview={onPreview}
                  onReingest={onReingest}
                  onDelete={onDelete}
                />
              </li>
            ))}
          </ul>
          {page.subfolders_more && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" role="note">
              Showing the first 500 folders here. Search by file name to reach the rest.
            </p>
          )}
          {page.files_total > page.files_page_size && (
            <Pager
              label="Files pages"
              param="files_page"
              page={page.files_page}
              range={{ total: page.files_total, pageSize: page.files_page_size, noun: 'files' }}
            />
          )}
        </>
      )}
      {q && (
        <DocumentHits
          search={(term, signal, narrow) => client.searchDocuments(page.id, term, signal, narrow)}
          q={q}
          title="Found inside other files"
          emptyText={`No other file mentions “${q}”.`}
          collectionId={page.id}
          minTerm={1}
          hidden={new Set(page.files.map((file) => file.id))}
          detailsHref={(document) =>
            document.fileId ? fileHref(page.slug, document.fileId) : null
          }
        />
      )}
      {dragging && (
        <div
          aria-hidden="true"
          className="tw:pointer-events-none tw:absolute tw:inset-0 tw:z-10 tw:flex tw:flex-col tw:items-center tw:justify-center tw:gap-2 tw:rounded-xl tw:bg-muted tw:text-sm"
        >
          <Upload size={24} />
          <span>Drop to add files to {dropTarget}</span>
        </div>
      )}
    </div>
  )
}

const folderTrail = (root: string, folder: string): { name: string; path: string }[] => {
  const base = root ? `${root}/` : ''
  if (folder === root || !folder.startsWith(base)) return []
  const parts = folder.slice(base.length).split('/').filter(Boolean)
  return parts.map((name, index) => ({ name, path: base + parts.slice(0, index + 1).join('/') }))
}
