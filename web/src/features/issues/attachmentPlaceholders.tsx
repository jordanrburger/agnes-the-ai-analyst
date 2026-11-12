import { useMemo } from 'react'
import { IssueImage, type Components } from './IssueMarkdown'

export const REMOVED_NOTE = 'Removed by support'

const UNAVAILABLE_NOTE = 'Not available'

const PENDING_NOTE = 'On its way'

const ID = /^[A-Za-z0-9_-]{1,128}$/

type AttachmentRefs = ReadonlyArray<Record<string, unknown>>

export interface AttachmentStates {
  removed?: AttachmentRefs
  unavailable?: AttachmentRefs
  pending?: AttachmentRefs
}

export function placeholderLabels(states: AttachmentStates): Map<string, string> {
  const labels = new Map<string, string>()
  const notes: [AttachmentRefs | undefined, string][] = [
    [states.removed, REMOVED_NOTE],
    [states.unavailable, UNAVAILABLE_NOTE],
    [states.pending, PENDING_NOTE],
  ]
  for (const [refs, note] of notes) {
    for (const entry of refs ?? []) {
      if (typeof entry.id === 'string' && ID.test(entry.id)) {
        const name =
          typeof entry.filename === 'string' && entry.filename ? entry.filename : 'attachment'
        labels.set(entry.id, name + ' — ' + note)
      }
    }
  }
  return labels
}

export function placeholderLabel(
  url: string | undefined,
  issueId: string,
  labels: ReadonlyMap<string, string>,
): string | null {
  if (!url) return null
  const prefix = '/api/issues/' + encodeURIComponent(issueId) + '/attachments/'
  const target = url.trim()
  if (!target.startsWith(prefix)) return null
  return labels.get(target.slice(prefix.length)) ?? null
}

export function useAttachmentPlaceholders(
  issueId: string,
  states: AttachmentStates,
): Components | undefined {
  const key = JSON.stringify(
    [...placeholderLabels(states)].sort(([left], [right]) => left.localeCompare(right)),
  )
  return useMemo(() => {
    const labels = new Map<string, string>(JSON.parse(key) as [string, string][])
    if (labels.size === 0) return undefined
    return {
      a({ children, href, node: _node, ...rest }) {
        const label = placeholderLabel(href, issueId, labels)
        if (label !== null) return <em className="iss-file-placeholder">{label}</em>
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
      img(props) {
        const src = typeof props.src === 'string' ? props.src : undefined
        const label = placeholderLabel(src, issueId, labels)
        if (label !== null) return <em className="iss-file-placeholder">{label}</em>
        return <IssueImage {...props} />
      },
    }
  }, [key, issueId])
}
