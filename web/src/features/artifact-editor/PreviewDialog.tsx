import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { StateView } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { artifactEmbedsOn } from '../artifact-embeds/artifactEmbedsOn'
import { EmbedPlayerDialog } from '../artifact-embeds/EmbedPlayerDialog'
import { useEmbedPlayer } from '../artifact-embeds/useEmbedPlayer'
import { readableError, type EditorApi } from './api'

export function PreviewDialog({
  api,
  workingCopyId,
  revision,
  onClose,
}: {
  api: EditorApi
  workingCopyId: string
  revision: number
  onClose: () => void
}) {
  const [round, setRound] = useState(0)
  const code = useQuery({
    queryKey: ['artifact-editor', 'preview', workingCopyId, revision, round],
    queryFn: () => api.previewCode(workingCopyId, revision),
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
  })
  const readerOrigin = code.data ? originOf(code.data.url) : ''
  const player = useEmbedPlayer({ enabled: artifactEmbedsOn(), readerOrigin })
  return (
    <DialogShell
      open
      size="large"
      title="Preview"
      body="This is how the saved text looks to a reader. Nothing is published."
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={() => setRound((n) => n + 1)}>
            Reload
          </Button>
          <Button type="button" variant="primary" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      {code.isPending && <StateView state="loading" message="Preparing the preview" />}
      {code.isError && (
        <StateView
          state="failed"
          message={readableError(code.error, 'The preview did not load.')}
        />
      )}
      {code.isSuccess && (
        <iframe
          key={code.data.url}
          ref={player.frameRef('preview', code.data.url)}
          src={code.data.url}
          title="Preview of the document"
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          style={{
            width: '100%',
            height: '65dvh',
            border: '1px solid var(--ds-border)',
            borderRadius: 'var(--ds-radius-md)',
            background: 'var(--ds-surface)',
          }}
        />
      )}
      <EmbedPlayerDialog player={player} />
    </DialogShell>
  )
}

const originOf = (url: string): string => {
  try {
    return new URL(url).origin
  } catch {
    return ''
  }
}
