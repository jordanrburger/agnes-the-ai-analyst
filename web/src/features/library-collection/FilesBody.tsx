import { Button, SearchInput, Select } from '@keboola/design'
import { useState, type FormEvent } from 'react'
import { AppLink, Pager } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import type { CollectionClient } from './api'
import { ContentSearch } from './ContentSearch'
import { FileRow } from './FileRow'
import { FolderReindex } from './FolderReindex'
import type { CollectionFile, CollectionPage, CollectionSearch } from './types'
import { filterNote, isFileStatus, STATUS_LABEL } from './words'

const ALL = 'all'

export interface FilesBodyProps {
  page: CollectionPage
  client: CollectionClient
  queryKey: readonly unknown[]
  busyFileId: string | null
  searchHref: (search: CollectionSearch) => string
  onSearch: (search: CollectionSearch) => void
  onPreview: (file: CollectionFile) => void
  onReingest: (file: CollectionFile) => void
  onDelete: (file: CollectionFile) => void
}

export const FilesBody = ({
  page,
  client,
  queryKey,
  busyFileId,
  searchHref,
  onSearch,
  onPreview,
  onReingest,
  onDelete,
}: FilesBodyProps) => {
  const [term, setTerm] = useState(page.q)
  const status = page.status || undefined
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    onSearch({ q: term.trim() || undefined, status })
  }
  const statusItems = [
    { value: ALL, label: `All statuses (${page.files_total_all})` },
    ...page.status_counts.map((c) => ({
      value: c.status,
      label: `${STATUS_LABEL[c.status]} (${c.count})`,
    })),
  ]
  const filtered = page.q !== '' || page.status !== ''
  const canDelete = page.can_manage && !page.source_managed_by
  const folderHref = (path: string) => searchHref({ q: path })
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <form
        role="search"
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-2"
        onSubmit={submit}
      >
        <SearchInput
          type="search"
          className="tw:min-w-40 tw:flex-1"
          aria-label="Search files by name"
          placeholder="Search files by name…"
          autoComplete="off"
          value={term}
          disableDebounce
          onValueChange={setTerm}
        />
        <Select
          aria-label="Filter by processing status"
          items={statusItems}
          value={status && isFileStatus(status) ? status : ALL}
          onValueChange={(value) =>
            onSearch({
              q: page.q || undefined,
              status: value && value !== ALL ? String(value) : undefined,
            })
          }
        />
        <Button type="submit" variant="secondary" size="small">
          Search
        </Button>
      </form>
      {filtered && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {filterNote(page)} <AppLink href={searchHref({})}>Clear</AppLink>
        </p>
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
      {page.files.length === 0 ? (
        filtered ? (
          <StateView state="empty" message="No files match this search." />
        ) : (
          <StateView state="empty" message="No files yet — drop some below." />
        )
      ) : (
        <>
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {page.files.map((file) => (
              <li key={file.id}>
                <FileRow
                  file={file}
                  slug={page.slug}
                  canDelete={canDelete}
                  canReingest={
                    page.is_admin &&
                    ['rejected', 'needs_review', 'indexed'].includes(file.processing_status)
                  }
                  busy={busyFileId === file.id}
                  folderHref={folderHref}
                  onPreview={onPreview}
                  onReingest={onReingest}
                  onDelete={onDelete}
                />
              </li>
            ))}
          </ul>
          <Pager
            label="Files pages"
            param="files_page"
            page={page.files_page}
            range={{ total: page.files_total, pageSize: page.files_page_size, noun: 'files' }}
          />
        </>
      )}
      {page.q !== '' && (
        <ContentSearch client={client} collectionId={page.id} slug={page.slug} q={page.q} />
      )}
    </div>
  )
}
