import { Button } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import type { ArtifactDetailApi } from '../artifact-detail/api'
import { GuestsSection } from '../artifact-detail/GuestsSection'

export function GuestsDialog({
  client,
  artifactId,
  onClose,
}: {
  client: ArtifactDetailApi
  artifactId: string
  onClose: () => void
}) {
  const [draft, setDraft] = useState(false)
  return (
    <DialogShell
      open
      title="Share with guests"
      size="large"
      dirty={draft}
      onDismiss={onClose}
      body={<GuestsSection client={client} artifactId={artifactId} onDirtyChange={setDraft} />}
      actions={<Button onClick={onClose}>Done</Button>}
    />
  )
}
