import type { DocumentationEntry } from './types'

export function docCard(page: DocumentationEntry) {
  return (
    <a className="docs-card-link" href={`/documentation/${page.slug}`}>
      <span className="docs-card-title">{page.title}</span>{' '}
      <span className="docs-card-summary">{page.summary}</span>
      {page.snippet && (
        <>
          {' '}
          <span className="docs-card-snippet">{page.snippet}</span>
        </>
      )}
    </a>
  )
}
