import type { DocumentationEntry } from './types'

export function docCard(page: DocumentationEntry) {
  return (
    <a
      className="tw:flex tw:h-full tw:flex-col tw:gap-1 tw:text-foreground tw:no-underline"
      href={`/documentation/${page.slug}`}
    >
      <span className="tw:font-semibold">{page.title}</span>{' '}
      <span className="tw:text-sm tw:leading-relaxed tw:text-muted-foreground">
        {page.summary}
      </span>
      {page.snippet && (
        <>
          {' '}
          <span className="tw:mt-1 tw:text-xs tw:leading-relaxed tw:text-muted-foreground">
            {page.snippet}
          </span>
        </>
      )}
    </a>
  )
}
