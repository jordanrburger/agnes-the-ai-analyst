import { Link } from '@keboola/design'
import {
  directiveOf,
  isCredentialsTool,
  isPreviewTool,
  linkable,
  previewErrorMessage,
} from './dataApp'
import type { MessagePart } from './model'

export const DataAppNotes = ({
  parts,
  paneErrored,
}: {
  parts: readonly MessagePart[]
  paneErrored: ReadonlySet<string>
}) => {
  const origin = window.location.origin
  const notes = parts.flatMap((part) => {
    if (part.type !== 'tool' || !isPreviewTool(part.tool) || part.state === 'input-available') {
      return []
    }
    const result = part.result
    if (result === undefined) return []
    const directive = directiveOf(result)
    if (directive?.render === 'data_app_credentials') {
      const href = linkable(directive.url, origin)
      return [
        <div key={part.tool_use_id} className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
          {directive.url && (
            <p className="tw:m-0 tw:break-all">
              {href ? (
                <Link href={href} target="_blank" rel="noopener noreferrer">
                  {directive.url}
                </Link>
              ) : (
                directive.url
              )}
            </p>
          )}
          {directive.password && (
            <p className="tw:m-0 tw:flex tw:items-center tw:gap-2">
              <span className="tw:text-muted-foreground">Password:</span>
              <code>{directive.password}</code>
            </p>
          )}
        </div>,
      ]
    }
    if (directive || (!isCredentialsTool(part.tool) && paneErrored.has(part.tool_use_id))) return []
    return [
      <p key={part.tool_use_id} role="alert" className="tw:m-0 tw:text-sm tw:text-destructive">
        {previewErrorMessage(result)}
      </p>,
    ]
  })
  return notes.length > 0 ? <>{notes}</> : null
}
