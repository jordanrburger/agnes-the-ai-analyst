import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useId, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, DialogShell, Note } from '../../patterns'
import { artifactDetailApi } from '../artifact-detail/api'
import { newArtifactApi, type CreatedArtifact } from './newArtifactApi'

export async function createSpaceArtifact(client: ApiClient, title: string) {
  return newArtifactApi(client).create({
    title: title.trim(),
    markdown: `# ${title.trim()}`,
    visibility: 'instance',
  })
}

export async function setUpSpace(client: ApiClient, artifactId: string) {
  const details = artifactDetailApi(client)
  await details.setSpace(artifactId, true)
  const current = await details.spaceCuration(artifactId)
  await details.saveSpaceCuration(artifactId, {
    base_revision: current.revision,
    base_incarnation: current.incarnation,
    home_mode: 'index',
    index_layout: 'cards',
    members: current.members,
  })
}

export function NewSpaceDialog({
  client,
  onClose,
  onCreated,
}: {
  client: ApiClient
  onClose: () => void
  onCreated: (artifact: CreatedArtifact) => void
}) {
  const titleId = useId()
  const [title, setTitle] = useState('')
  const [created, setCreated] = useState<CreatedArtifact | null>(null)
  const retained = useRef<CreatedArtifact | null>(null)
  const [discard, setDiscard] = useState(false)
  const create = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: async () => {
      let artifact = retained.current
      if (!artifact) {
        artifact = await createSpaceArtifact(client, title)
        retained.current = artifact
        setCreated(artifact)
      }
      await setUpSpace(client, artifact.id)
      return artifact
    },
    onSuccess: onCreated,
  })
  const close = () => {
    if (create.isPending) return
    if (created || title.trim()) setDiscard(true)
    else onClose()
  }
  return (
    <>
      <DialogShell
        open
        title="New space"
        body="A space gets a space home that shows its artifacts as cards. You can change the layout or write the space home yourself later."
        initialFocusId={titleId}
        onDismiss={close}
        error={
          create.error
            ? created
              ? 'The artifact was made, but the space didn’t finish setting up. Try again to finish it.'
              : 'Couldn’t make the space. Try again.'
            : undefined
        }
        actions={
          <>
            <Button variant="invisible" disabled={create.isPending} onClick={close}>
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={create.isPending}
              disabledReason={title.trim() ? undefined : 'Enter a title.'}
              onClick={() => create.mutate()}
            >
              {create.isPending ? 'Creating…' : created ? 'Finish setting up' : 'Create space'}
            </Button>
          </>
        }
      >
        <FormGroup>
          <Label htmlFor={titleId}>Title</Label>
          <TextInput
            id={titleId}
            value={title}
            maxLength={500}
            disabled={create.isPending || created !== null}
            onValueChange={setTitle}
          />
        </FormGroup>
        <Note tone="neutral">
          Each artifact you add keeps its own sharing. Being in a space doesn’t change who can open
          it.
        </Note>
        {created && (
          <AppLink href={`/artifacts/${encodeURIComponent(created.id)}`}>
            Open the new artifact
          </AppLink>
        )}
      </DialogShell>
      <ConfirmAction
        open={discard}
        title={created ? 'Leave space setup?' : 'Discard space draft?'}
        body={
          created
            ? 'The new artifact stays. You can finish setting up the space from its Spaces section.'
            : 'The space has not been created.'
        }
        confirmLabel={created ? 'Leave setup' : 'Discard draft'}
        busy={false}
        onCancel={() => setDiscard(false)}
        onConfirm={onClose}
      />
    </>
  )
}
