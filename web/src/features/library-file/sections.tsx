import { KeyRound, Layers, Network, Search, Share2 } from '@keboola/design/icons'
import {
  AccessCell,
  AppLink,
  FactList,
  RelatedList,
  Timestamp,
  levelOfVisibility,
  SHARING_LABEL,
  StatusMark,
  type DetailSection,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { GraphCard } from './GraphCard'
import type { FileGraph, FilePage } from './types'
import { indexingProse, sharingActionLabel, statusLabel, statusTone } from './words'

const ICON = 16

const collectionHref = (file: FilePage) => `/library/${encodeURIComponent(file.collection_slug)}`

export interface MainContext {
  brand: string
  graph: FileGraph | undefined
  graphPending: boolean
}

export const mainSections = (file: FilePage, ctx: MainContext): DetailSection[] => {
  const sections: DetailSection[] = [
    {
      id: 'sharing-here',
      title: 'How sharing works here',
      icon: <KeyRound aria-hidden size={ICON} />,
      body: (
        <p className="tw:m-0">
          This file has its own sharing, separate from{' '}
          <AppLink href={collectionHref(file)}>{file.collection_name}</AppLink>. Sharing the
          collection shares everything in it; sharing this file shares only this file. Move it
          between collections by dragging it in the Library.
        </p>
      ),
    },
    {
      id: 'indexing',
      title: 'Indexing',
      icon: <Search aria-hidden size={ICON} />,
      body: <p className="tw:m-0">{indexingProse(file, ctx.brand)}</p>,
    },
  ]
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

export const asideSections = (file: FilePage, onShare: () => void): DetailSection[] => {
  const level = levelOfVisibility(file.visibility)
  return [
    {
      id: 'facts',
      title: '',
      body: (
        <FactList
          facts={[
            { label: 'Format', value: file.file_type.toUpperCase() || 'Unknown' },
            { label: 'Size', value: file.size_label ?? '' },
            {
              label: 'Indexing',
              value: (
                <StatusMark
                  tone={statusTone(file.processing_status)}
                  label={statusLabel(file.processing_status)}
                />
              ),
            },
            { label: 'Added', value: file.created_at ? <Timestamp value={file.created_at} /> : '' },
          ]}
        />
      ),
    },
    {
      id: 'sharing',
      title: 'Sharing',
      icon: <Share2 aria-hidden size={ICON} />,
      body: (
        <AccessCell
          level={level}
          label={SHARING_LABEL[level]}
          size="panel"
          actionLabel={file.can_share ? sharingActionLabel(file, SHARING_LABEL[level]) : undefined}
          onChange={file.can_share ? onShare : undefined}
        />
      ),
    },
    {
      id: 'collection',
      title: 'In this collection',
      icon: <Layers aria-hidden size={ICON} />,
      body: (
        <RelatedList
          label="In this collection"
          items={[
            {
              href: collectionHref(file),
              label: file.collection_name,
              kind: 'collection',
              meta: 'Collection',
            },
          ]}
        />
      ),
    },
  ]
}
