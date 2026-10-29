import { Button } from '@keboola/design'
import { BookOpen, FileText, Network, Pencil, Share2, Sparkles, User } from '@keboola/design/icons'
import type { ReactNode } from 'react'
import {
  AccessCell,
  FactList,
  levelOfVisibility,
  SHARING_LABEL,
  StatusMark,
  type DetailSection,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { AddFiles } from './AddFiles'
import { FactsBody } from './FactsBody'
import type { CollectionFacts, CollectionPage } from './types'
import { noun, shareNote, sharingActionLabel } from './words'

const ICON = 16

export interface MainSectionsContext {
  files: ReactNode
  facts: CollectionFacts | undefined
  factsPending: boolean
  uploading: boolean
  onUpload: (files: File[]) => Promise<void>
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
  if (!page.source_managed_by && !page.can_edit) return sections
  sections.push({
    id: 'add-files',
    title: 'Add files',
    icon: <FileText aria-hidden size={ICON} />,
    body: <AddFiles page={page} busy={ctx.uploading} onUpload={ctx.onUpload} />,
  })
  return sections
}

export interface AsideSectionsContext {
  brand: string
  onShare: () => void
  onEdit: () => void
  onDelete: () => void
}

const factRows = (page: CollectionPage) => {
  const n = page.files_total_all
  const rows = [{ label: 'Files', value: n ? String(n) : 'None yet' }]
  if (page.source_label) rows.push({ label: 'Source', value: page.source_label })
  const facts: { label: string; value: ReactNode }[] = [...rows]
  if (n) {
    facts.push({
      label: 'Searchable',
      value: (
        <StatusMark
          tone={page.files_indexed_total === n ? 'ready' : 'needs-you'}
          label={`${page.files_indexed_total} of ${n}`}
        />
      ),
    })
  }
  if (page.created_at) facts.push({ label: 'Created', value: page.created_at.slice(0, 10) })
  return facts
}

export const asideSections = (page: CollectionPage, ctx: AsideSectionsContext): DetailSection[] => {
  const level = levelOfVisibility(page.visibility)
  const sections: DetailSection[] = []
  if (page.description) {
    sections.push({
      id: 'about',
      title: `About this ${noun(page)}`,
      icon: <BookOpen aria-hidden size={ICON} />,
      body: <p className="tw:m-0 tw:whitespace-pre-line">{page.description}</p>,
    })
  }
  sections.push({ id: 'facts', title: '', body: <FactList facts={factRows(page)} /> })
  if (page.owner_name) {
    sections.push({
      id: 'owner',
      title: 'Owner',
      icon: <User aria-hidden size={ICON} />,
      body: page.owner_name,
    })
  }
  sections.push({
    id: 'sharing',
    title: 'Sharing',
    icon: <Share2 aria-hidden size={ICON} />,
    body: (
      <div className="tw:flex tw:flex-col tw:gap-2">
        <AccessCell
          level={level}
          label={SHARING_LABEL[level]}
          size="panel"
          actionLabel={page.can_share ? sharingActionLabel(page, SHARING_LABEL[level]) : undefined}
          onChange={page.can_share ? ctx.onShare : undefined}
        />
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{shareNote(page)}</p>
      </div>
    ),
  })
  sections.push({
    id: 'usage',
    title: 'How this is used',
    icon: <Sparkles aria-hidden size={ICON} />,
    body: (
      <p className="tw:m-0">
        Every indexed file here is searchable by your agents. Ask {ctx.brand} a question and it
        answers from this {noun(page)}.
      </p>
    ),
  })
  if (page.can_manage) {
    sections.push({
      id: 'manage',
      title: `Manage this ${noun(page)}`,
      icon: <Pencil aria-hidden size={ICON} />,
      body: (
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          {!page.source_managed_by && (
            <Button type="button" variant="secondary" size="small" onClick={ctx.onEdit}>
              Edit details
            </Button>
          )}
          <Button type="button" variant="danger" size="small" onClick={ctx.onDelete}>
            Delete {noun(page)}
          </Button>
        </div>
      ),
    })
  }
  return sections
}
