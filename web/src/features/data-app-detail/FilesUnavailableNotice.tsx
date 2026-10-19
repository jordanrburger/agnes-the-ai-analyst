import { filesUnavailableMessage } from '../../api/errorMessages'

export function FilesUnavailableNotice({ reason }: { reason: string }) {
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" role="status">
      {filesUnavailableMessage(reason)}
    </p>
  )
}
