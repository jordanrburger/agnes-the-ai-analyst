import { Button } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { useDiscardGuard } from '../../patterns/DialogShell'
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
  const done = useDiscardGuard({ open: true, dirty: draft })
  return (
    <>
      <DialogShell
        open
        title="Guests"
        dirty={draft}
        onDismiss={onClose}
        body={
          <GuestsSection
            client={client}
            artifactId={artifactId}
            onDirtyChange={setDraft}
            titled={false}
          />
        }
        actions={<Button onClick={() => done.dismiss(onClose)}>Done</Button>}
      />
      {done.prompt}
    </>
  )
}
