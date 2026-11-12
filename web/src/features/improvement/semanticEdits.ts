import { label, TARGET_LABELS } from './format'
import { viewHref } from '../../patterns/listState'
import { IMPROVEMENT_PATH } from './paths'
import { statusTotal, type StatusCounts } from './proposalList'
import { pluralWord } from '../../patterns/pluralize'

export interface SemanticEditLink {
  label: string
  href: string
}

const SEMANTIC_FILTER = { f: { target: [label(TARGET_LABELS, 'semantic_model')] } }

const edits = (n: number) => `${n} semantic-layer ${pluralWord(n, 'edit')}`

export const semanticReviewHref = (view?: 'applied'): string =>
  viewHref(IMPROVEMENT_PATH, SEMANTIC_FILTER, view)

export const semanticEditLinks = (counts: StatusCounts): SemanticEditLink[] => {
  const waiting = statusTotal(counts, 'open')
  const applied = statusTotal(counts, 'applied')
  return [
    ...(waiting > 0
      ? [
          {
            label: `${edits(waiting)} ${pluralWord(waiting, 'waits', 'wait')} in Review →`,
            href: semanticReviewHref(),
          },
        ]
      : []),
    ...(applied > 0
      ? [
          {
            label: `${edits(applied)} ${pluralWord(applied, 'was', 'were')} applied →`,
            href: semanticReviewHref('applied'),
          },
        ]
      : []),
  ]
}

export const semanticEditsFallbackLinks: SemanticEditLink[] = [
  {
    label: 'Could not count the semantic-layer edits. Open them in Review →',
    href: semanticReviewHref(),
  },
]
