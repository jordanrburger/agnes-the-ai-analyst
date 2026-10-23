import { PromptInput } from '@keboola/design'
import { useState, type RefObject } from 'react'
import type { ApiClient } from '../../api/client'
import type { SessionRow } from './api'
import { overCapLabel } from './artifactPick'
import { ComposerAttachmentStrip } from './ComposerAttachmentStrip'
import { ComposerDialogs } from './ComposerDialogs'
import { PAUSED_PLACEHOLDER } from './errorCopy'
import { PlusMenu, type UploadAction } from './PlusMenu'
import type { ComposerAttachments } from './useComposerAttachments'

export interface ComposerProps {
  value: string
  onValueChange: (value: string) => void
  onSend: (text: string) => void
  onStop: () => void
  onFocus: () => void
  onEscape: () => void
  textareaRef: RefObject<HTMLTextAreaElement | null>
  streaming: boolean
  busy: boolean
  readOnly: boolean
  paused: boolean
  waitingOn: 'approval' | 'question' | null
  history: string[]
  api: ApiClient
  brand: string
  chatId: string | null
  sessions: readonly SessionRow[]
  attachments: ComposerAttachments
  canArtifacts: boolean
  dragActive: boolean
}

const placeholderFor = (
  readOnly: boolean,
  paused: boolean,
  waitingOn: ComposerProps['waitingOn'],
) => {
  if (readOnly) return 'This conversation is read-only'
  if (paused) return PAUSED_PLACEHOLDER
  if (waitingOn === 'question') return 'Pick an answer above…'
  if (waitingOn === 'approval') return 'Pick an option above…'
  return 'Ask a question…'
}

export const Composer = ({
  value,
  onValueChange,
  onSend,
  onStop,
  onFocus,
  onEscape,
  textareaRef,
  streaming,
  busy,
  readOnly,
  paused,
  waitingOn,
  history,
  api,
  brand,
  chatId,
  sessions,
  attachments,
  canArtifacts,
  dragActive,
}: ComposerProps) => {
  const [dialog, setDialog] = useState<UploadAction | null>(null)
  const overCap = overCapLabel(attachments.artifacts.length) !== ''
  return (
    <div
      className={`tw:mx-auto tw:w-full tw:max-w-4xl tw:px-4 tw:pb-4${dragActive ? ' tw:rounded-xl tw:outline-2 tw:outline-dashed tw:outline-primary' : ''}`}
      onFocus={onFocus}
      onKeyDownCapture={(event) => {
        if (event.key === 'Escape') onEscape()
      }}
    >
      <PromptInput
        value={value}
        onValueChange={onValueChange}
        onSend={(text) => {
          if ((!text.trim() && attachments.count === 0) || paused || overCap) return
          onSend(text)
          onValueChange('')
        }}
        onAbort={onStop}
        textareaRef={textareaRef}
        status={streaming ? 'streaming' : 'ready'}
        busy={busy}
        disabled={readOnly || paused}
        blurOnEscape
        canSubmitEmpty={attachments.count > 0}
        disableSubmit={overCap}
        onPasteFiles={attachments.addFiles}
        prefix={
          <PlusMenu
            brand={brand}
            artifacts={canArtifacts}
            disabled={readOnly || paused}
            onChoose={setDialog}
          />
        }
        attachments={
          attachments.count > 0 ? <ComposerAttachmentStrip attachments={attachments} /> : undefined
        }
        history={history}
        placeholder={placeholderFor(readOnly, paused, waitingOn)}
        aria-label="Message"
        autoFocus
      />
      <ComposerDialogs
        action={dialog}
        api={api}
        brand={brand}
        chatId={chatId}
        sessions={sessions}
        attachments={attachments}
        onClose={() => setDialog(null)}
      />
    </div>
  )
}
