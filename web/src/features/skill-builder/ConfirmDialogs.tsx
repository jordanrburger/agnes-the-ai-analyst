import { ConfirmAction } from '../../patterns'
import { TYPES } from './types'
import type { SkillBuilder } from './useSkillBuilder'

export function ConfirmDialogs({ builder }: { builder: SkillBuilder }) {
  const { type, draft, bundle, pendingReplace, confirmRemove, confirmDiscard } = builder
  if (!type) return null
  const config = TYPES[type]
  const isBundle = config.source === 'bundle'
  const fileName = (isBundle ? bundle?.name : draft.source_file?.name) || 'this file'
  return (
    <>
      <ConfirmAction
        open={pendingReplace !== null}
        title={`Replace the ${config.bodyLabel.toLowerCase()}?`}
        body={`Replace the ${config.bodyLabel.toLowerCase()} you have written with the contents of ${pendingReplace?.name ?? 'that file'}?`}
        confirmLabel="Replace"
        busy={false}
        onCancel={builder.cancelReplaceFile}
        onConfirm={builder.confirmReplaceFile}
      />
      <ConfirmAction
        open={confirmRemove}
        title={`Remove ${fileName}?`}
        body={
          isBundle
            ? undefined
            : 'Its contents go with it — the file on your computer is not touched.'
        }
        confirmLabel="Remove"
        busy={false}
        onCancel={builder.cancelRemoveFile}
        onConfirm={builder.removeFile}
      />
      <ConfirmAction
        open={confirmDiscard}
        title={`Discard this ${config.label.toLowerCase()} draft?`}
        body="It is only saved in this browser and cannot be recovered."
        confirmLabel="Discard draft"
        busy={false}
        onCancel={builder.cancelDiscard}
        onConfirm={builder.discardDraft}
      />
    </>
  )
}
