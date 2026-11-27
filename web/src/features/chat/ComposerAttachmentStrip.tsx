import { AttachmentChip } from '@keboola/design'
import { fileSize } from '../../patterns/Composer'
import { artifactLabel, overCapLabel } from './artifactPick'
import type { ComposerAttachments } from './useComposerAttachments'
import { ConversionMark } from './ConversionMark'
import { conversionLabel } from './uploadConversion'

export const ComposerAttachmentStrip = ({
  attachments,
  queuedArtifacts = 0,
}: {
  attachments: ComposerAttachments
  queuedArtifacts?: number
}) => {
  const over = overCapLabel(attachments.artifacts.length, queuedArtifacts)
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
      {attachments.items.map((item) => (
        <AttachmentChip
          key={item.id}
          name={item.uploadName}
          status={item.status}
          error={item.error ?? undefined}
          thumbnailUrl={item.previewUrl ?? undefined}
          trailing={
            conversionLabel(item.conversion) ? (
              <ConversionMark status={item.conversion} />
            ) : item.file ? (
              fileSize(item.file.size)
            ) : undefined
          }
          onRemove={() => attachments.remove(item.id)}
        />
      ))}
      {attachments.artifacts.map((item) => (
        <AttachmentChip
          key={item.ref}
          name={artifactLabel(item)}
          status="ready"
          onRemove={() => attachments.removeArtifact(item.ref)}
        />
      ))}
      {over && (
        <span role="status" className="tw:text-xs tw:text-destructive">
          {over}
        </span>
      )}
    </div>
  )
}
