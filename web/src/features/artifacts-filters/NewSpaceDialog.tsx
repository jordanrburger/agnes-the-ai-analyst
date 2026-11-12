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
    meta: { errorShownInline: true },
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
        body="Create a Space with an automatic Home Page and cards. You can change the layout or use authored content later."
        initialFocusId={titleId}
        onDismiss={close}
        error={
          create.error
            ? created
              ? 'The Artifact was created, but space setup did not finish. Retry setup to continue with the same Artifact.'
              : 'Could not create the space. Try again.'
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
              {create.isPending ? 'Creating…' : created ? 'Retry space setup' : 'Create space'}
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
          The Home Page starts with an automatic overview using cards. Each member keeps its own
          sharing rules.
        </Note>
        {created && (
          <AppLink href={`/artifacts/${encodeURIComponent(created.id)}`}>
            Open the created Artifact
          </AppLink>
        )}
      </DialogShell>
      <ConfirmAction
        open={discard}
        title={created ? 'Leave space setup?' : 'Discard space draft?'}
        body={
          created
            ? 'The created Artifact remains available. You can finish space setup from its Spaces section.'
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
