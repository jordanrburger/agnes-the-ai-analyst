import { AttachmentChip } from '@keboola/design'
import { ComposerAttachments as FileCards } from '../../patterns/Composer'
import { artifactLabel, overCapLabel } from './artifactPick'
import type { ComposerAttachments } from './useComposerAttachments'
import { ConversionMark } from './ConversionMark'
import { conversionLabel } from './uploadConversion'

export const ComposerAttachmentStrip = ({ attachments }: { attachments: ComposerAttachments }) => {
  const over = overCapLabel(attachments.artifacts.length)
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-1">
      <FileCards
        items={attachments.items
          .filter((item) => item.status === 'ready' && !conversionLabel(item.conversion))
          .map((item) => ({
            id: item.id,
            name: item.uploadName,
            size: item.file?.size,
            type: item.file?.type,
            previewUrl: item.previewUrl ?? undefined,
          }))}
        onRemove={(id) => attachments.remove(id)}
      />
      {attachments.items.map((item) => {
        if (item.status === 'ready' && !conversionLabel(item.conversion)) return null
        const badge = conversionLabel(item.conversion)
        return (
          <AttachmentChip
            key={item.id}
            name={item.uploadName}
            status={item.status}
            error={item.error ?? undefined}
            thumbnailUrl={item.previewUrl ?? undefined}
            trailing={badge ? <ConversionMark status={item.conversion} /> : undefined}
            onRemove={() => attachments.remove(item.id)}
          />
        )
      })}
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
