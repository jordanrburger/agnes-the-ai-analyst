import { useMemo } from 'react'
import type { ComponentProps } from 'react'
import type { Markdown } from '@keboola/design'

type Components = NonNullable<ComponentProps<typeof Markdown>['components']>

export const REMOVED_NOTE = 'Removed by support'

const ID = /^[A-Za-z0-9_-]{1,128}$/

export function removedFilenames(
  removed: ReadonlyArray<Record<string, unknown>>,
): Map<string, string> {
  const names = new Map<string, string>()
  for (const entry of removed) {
    if (typeof entry.id === 'string' && ID.test(entry.id)) {
      names.set(entry.id, typeof entry.filename === 'string' ? entry.filename : '')
    }
  }
  return names
}

export function removedAttachmentId(
  url: string | undefined,
  issueId: string,
  names: ReadonlyMap<string, string>,
): string | null {
  if (!url) return null
  const prefix = '/api/issues/' + encodeURIComponent(issueId) + '/attachments/'
  const target = url.trim()
  if (!target.startsWith(prefix)) return null
  const id = target.slice(prefix.length)
  return names.has(id) ? id : null
}

function RemovedPlaceholder({ name }: { name: string }) {
  return (
    <em className="iss-file-removed-inline">{(name || 'attachment') + ' — ' + REMOVED_NOTE}</em>
  )
}

export function useRemovedAttachmentComponents(
  issueId: string,
  removed: ReadonlyArray<Record<string, unknown>>,
): Components | undefined {
  const key = JSON.stringify(
    [...removedFilenames(removed)].sort(([left], [right]) => left.localeCompare(right)),
  )
  return useMemo(() => {
    const names = new Map<string, string>(JSON.parse(key) as [string, string][])
    if (names.size === 0) return undefined
    return {
      a({ children, href, node: _node, ...rest }) {
        const id = removedAttachmentId(href, issueId, names)
        if (id !== null) return <RemovedPlaceholder name={names.get(id) ?? ''} />
        const isExternal = !!href && /^https?:\/\//.test(href)
        return (
          <a
            href={href}
            {...(isExternal ? { target: '_blank', rel: 'noopener noreferrer' } : null)}
            {...rest}
          >
            {children}
          </a>
        )
      },
      img({ src, alt, node: _node, ...rest }) {
        const id = removedAttachmentId(typeof src === 'string' ? src : undefined, issueId, names)
        if (id !== null) return <RemovedPlaceholder name={names.get(id) ?? ''} />
        return <img src={src} alt={alt} {...rest} />
      },
    }
  }, [key, issueId])
}
