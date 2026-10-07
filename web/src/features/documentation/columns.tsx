import { IndexCardLink } from '../../patterns'
import type { DocumentationEntry } from './types'

export function docCard(page: DocumentationEntry) {
  return (
    <IndexCardLink
      href={`/documentation/${page.slug}`}
      title={page.title}
      description={page.summary}
      detail={page.snippet}
    />
  )
}
