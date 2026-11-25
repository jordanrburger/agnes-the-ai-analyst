import { FileText, Info, Network, Share2 } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import {
  AccessCell,
  FactList,
  levelOfVisibility,
  SHARING_LABEL,
  StatusMark,
  Timestamp,
  type DetailSection,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { FactsBody } from './FactsBody'
import type { CollectionFacts, CollectionPage } from './types'
import { filesNotReady, noun, sharedWithLine, shareNote, sharingActionLabel } from './words'

const ICON = 16

export interface MainSectionsContext {
  files: ReactNode
  facts: CollectionFacts | undefined
  factsPending: boolean
}

export const mainSections = (page: CollectionPage, ctx: MainSectionsContext): DetailSection[] => {
  const sections: DetailSection[] = [
    {
      id: 'files-section',
      title: 'Files',
      icon: <FileText aria-hidden size={ICON} />,
      body: ctx.files,
    },
  ]
  if (page.facts_available && (ctx.factsPending || ctx.facts?.section)) {
    sections.push({
      id: 'facts-section',
      title: 'Facts',
      icon: <Network aria-hidden size={ICON} />,
      body: ctx.facts?.section ? (
        <FactsBody section={ctx.facts.section} />
      ) : (
        <StateView state="loading" message="Loading facts…" />
      ),
    })
  }
  return sections
}

export interface AsideSectionsContext {
  onShare: () => void
}

const detailRows = (page: CollectionPage) => {
  const rows: { label: string; value: ReactNode }[] = []
  if (page.owner_name) rows.push({ label: 'Owner', value: page.owner_name })
  if (page.created_at)
    rows.push({
      label: 'Created',
      value: <Timestamp value={page.created_at} dateOnly focusable={false} />,
    })
  if (page.source_label) rows.push({ label: 'Source', value: page.source_label })
  if (page.files_total_all && filesNotReady(page) > 0) {
    rows.push({
      label: 'Searchable',
      value: (
        <StatusMark
          tone="needs-you"
          label={`${page.files_indexed_total} of ${page.files_total_all}`}
        />
      ),
    })
  }
  return rows
}

export const asideSections = (page: CollectionPage, ctx: AsideSectionsContext): DetailSection[] => {
  const level = levelOfVisibility(page.visibility)
  const sections: DetailSection[] = [
    {
      id: 'sharing',
      title: 'Who can see it',
      icon: <Share2 aria-hidden size={ICON} />,
      body: (
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
          <AccessCell
            level={level}
            label={SHARING_LABEL[level]}
            size="panel"
            actionLabel={
              page.can_share ? sharingActionLabel(page, SHARING_LABEL[level]) : undefined
            }
            onChange={page.can_share ? ctx.onShare : undefined}
          />
          {sharedWithLine(page.shared_with ?? [], page.can_share) && (
            <p className="tw:m-0 tw:text-sm">
              {sharedWithLine(page.shared_with ?? [], page.can_share)}
            </p>
          )}
          {page.can_share && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{shareNote(page)}</p>
          )}
          {page.sharepoint_visible_to && page.sharepoint_visible_to.length > 0 && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              In SharePoint, this folder is visible to {page.sharepoint_visible_to.join(', ')}.
            </p>
          )}
        </div>
      ),
    },
  ]
  const rows = detailRows(page)
  if (rows.length) {
    sections.push({
      id: 'details',
      title: 'Details',
      icon: <Info aria-hidden size={ICON} />,
      body: <FactList facts={rows} />,
    })
  }
  if (page.source_managed_by) {
    sections.push({
      id: 'source',
      title: 'Where files come from',
      body: (
        <p className="tw:m-0 tw:text-sm">
          The {page.source_managed_by} connection keeps this {noun(page)} in sync, so files are
          added and removed there.
        </p>
      ),
    })
  }
  return sections
}
