import { Button } from '@keboola/design'
import { FileText, Info, Network, Share2, Table2 } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import {
  AccessCell,
  AppLink,
  CopyValue,
  FactList,
  Timestamp,
  levelOfVisibility,
  SHARING_LABEL,
  StatusMark,
  type DetailSection,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { GraphCard } from './GraphCard'
import { InlinePreview, previewUrl } from './InlinePreview'
import type { FileGraph, FilePage } from './types'
import { sharedWithLine } from '../library-collection/words'
import { ownShareLabel, sharingActionLabel, statusLabel, statusTone } from './words'

const ICON = 16

export const collectionHref = (file: FilePage, folder?: string) =>
  `/library/${encodeURIComponent(file.collection_slug)}${
    folder ? `?${new URLSearchParams({ folder }).toString()}` : ''
  }`

export interface MainContext {
  graph: FileGraph | undefined
  graphPending: boolean
  onFullScreen: () => void
}

export const mainSections = (file: FilePage, ctx: MainContext): DetailSection[] => {
  const sections: DetailSection[] = []
  sections.push({
    id: 'preview',
    title: 'Preview',
    icon: <FileText aria-hidden size={ICON} />,
    actions: (
      <Button type="button" variant="invisible" size="small" onClick={ctx.onFullScreen}>
        Open full screen
      </Button>
    ),
    body: (
      <InlinePreview
        url={previewUrl(file.collection_id, file.id)}
        name={file.filename}
        fileType={file.file_type}
      />
    ),
  })
  if (file.graph_available && (ctx.graphPending || ctx.graph?.card)) {
    sections.push({
      id: 'facts-section',
      title: 'Knowledge graph',
      icon: <Network aria-hidden size={ICON} />,
      body: ctx.graph?.card ? (
        <GraphCard card={ctx.graph.card} />
      ) : (
        <StateView state="loading" message="Loading the knowledge graph…" />
      ),
    })
  }
  return sections
}

export interface AsideContext {
  onShareCollection: () => void
  onShareFile: () => void
}

const access = (file: FilePage, ctx: AsideContext): ReactNode => {
  const own = levelOfVisibility(file.visibility)
  if (!file.via_collection) {
    return (
      <div className="tw:flex">
        <AccessCell
          level={own}
          label={SHARING_LABEL[own]}
          size="panel"
          actionLabel={file.can_share ? sharingActionLabel(file, SHARING_LABEL[own]) : undefined}
          onChange={file.can_share ? ctx.onShareFile : undefined}
        />
      </div>
    )
  }
  const inherited = levelOfVisibility(file.collection_visibility)
  const label = SHARING_LABEL[inherited]
  if (file.collection_single) {
    return (
      <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
        <AccessCell
          level={inherited}
          label={label}
          size="panel"
          actionLabel={file.can_share ? sharingActionLabel(file, label) : undefined}
          onChange={file.can_share ? ctx.onShareCollection : undefined}
        />
        {file.collection_shared_with && file.collection_shared_with.length > 0 && (
          <p className="tw:m-0 tw:text-sm">
            {sharedWithLine(file.collection_shared_with, file.can_share)}
          </p>
        )}
        {own !== 'private' && (
          <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
            <span className="tw:text-sm">The file is also shared on its own</span>
            <AccessCell
              level={own}
              label={SHARING_LABEL[own]}
              size="panel"
              actionLabel={
                file.can_share ? sharingActionLabel(file, SHARING_LABEL[own]) : undefined
              }
              onChange={file.can_share ? ctx.onShareFile : undefined}
            />
          </div>
        )}
      </div>
    )
  }
  const ownLabel = ownShareLabel(file)
  const groups = sharedWithLine(file.collection_shared_with ?? [], file.can_share)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <AccessCell level={inherited} label={label} size="panel" />
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Through <AppLink href={collectionHref(file)}>{file.collection_name}</AppLink>
      </p>
      {groups && <p className="tw:m-0 tw:text-sm">{groups}</p>}
      {(file.can_share || ownLabel) && (
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
          <span className="tw:text-sm">Shared on its own</span>
          <AccessCell
            level={own}
            label={ownLabel || 'Not shared separately'}
            size="panel"
            actionLabel={
              file.can_share
                ? `Share ${file.filename} on its own, apart from its collection`
                : undefined
            }
            onChange={file.can_share ? ctx.onShareFile : undefined}
          />
        </div>
      )}
    </div>
  )
}

export const asideSections = (file: FilePage, ctx: AsideContext): DetailSection[] => {
  const rows: { label: string; value: ReactNode }[] = []
  if (file.created_at)
    rows.push({
      label: 'Added',
      value: <Timestamp value={file.created_at} dateOnly focusable={false} />,
    })
  if (file.folder_segments.length > 0)
    rows.push({
      label: 'Folder',
      value: (
        <AppLink href={collectionHref(file, file.folder_segments.join('/'))}>
          {file.folder_segments[file.folder_segments.length - 1]}
        </AppLink>
      ),
    })
  rows.push({
    label: 'Searchable',
    value: (
      <StatusMark
        tone={statusTone(file.processing_status)}
        label={file.processing_status === 'indexed' ? 'Yes' : statusLabel(file.processing_status)}
      />
    ),
  })
  return [
    {
      id: 'sharing',
      title: 'Who can see it',
      icon: <Share2 aria-hidden size={ICON} />,
      body: access(file, ctx),
    },
    ...tableSections(file),
    {
      id: 'details',
      title: 'Details',
      icon: <Info aria-hidden size={ICON} />,
      body: <FactList facts={rows} />,
    },
  ]
}

const tableSections = (file: FilePage): DetailSection[] => {
  const tables = file.tables ?? []
  return tables.length === 0
    ? []
    : [
        {
          id: 'tables',
          title: tables.length > 1 ? 'Tables' : 'Table',
          icon: <Table2 aria-hidden size={ICON} />,
          body: (
            <div className="tw:flex tw:flex-col tw:gap-3">
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                {tables.length > 1
                  ? 'Each sheet became a table. Query one by its name, in a workflow or with agnes query.'
                  : 'This file became a table. Query it by its name, in a workflow or with agnes query.'}
              </p>
              {tables.map((table) => (
                <CopyValue key={table.id} label="Table name" value={table.query_name} />
              ))}
            </div>
          ),
        },
      ]
}
