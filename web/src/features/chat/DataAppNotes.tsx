import {
  directiveOf,
  isCredentialsTool,
  isPreviewTool,
  linkable,
  previewErrorMessage,
} from './dataApp'
import type { MessagePart, ToolPart } from './model'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

export const hasDataAppNote = (
  part: MessagePart,
  paneErrored: ReadonlySet<string>,
): part is ToolPart => {
  if (part.type !== 'tool' || !isPreviewTool(part.tool) || part.state === 'input-available') {
    return false
  }
  if (part.result === undefined) return false
  const directive = directiveOf(part.result)
  if (directive?.render === 'data_app_credentials') return true
  return !directive && (isCredentialsTool(part.tool) || !paneErrored.has(part.tool_use_id))
}

export const DataAppNotes = ({
  parts,
  paneErrored,
  credentials = true,
}: {
  parts: readonly MessagePart[]
  paneErrored: ReadonlySet<string>
  credentials?: boolean
}) => {
  const origin = window.location.origin
  const notes = parts.flatMap((part) => {
    if (!hasDataAppNote(part, paneErrored)) return []
    const result = part.result
    const directive = directiveOf(result)
    if (directive?.render === 'data_app_credentials') {
      if (!credentials) return []
      const href = linkable(directive.url, origin)
      return [
        <div key={part.tool_use_id} className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
          {directive.url && (
            <p className="tw:m-0 tw:break-all">
              {href ? (
                <AppLink href={href} external className={TEXT_LINK}>
                  {directive.url}
                </AppLink>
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
    return [
      <p key={part.tool_use_id} role="alert" className="tw:m-0 tw:text-sm tw:text-destructive">
        {previewErrorMessage(result)}
      </p>,
    ]
  })
  return notes.length > 0 ? <>{notes}</> : null
}
