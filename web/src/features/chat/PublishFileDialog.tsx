import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { copyText, publishedText } from '../../patterns/useCopy'
import {
  designSystemItems,
  NEW_ARTIFACT_KEYS,
  newArtifactApi,
  NONE,
  visibilityItems,
} from '../artifacts-filters/newArtifactApi'
import type { ChatApi, SessionFile } from './api'
import { fileErrorMessage } from './sessionFiles'

const INSTANCE_DEFAULT = '__default__'

export const PublishFileDialog = ({
  api,
  client,
  chatId,
  file,
  publicLinks,
  onClose,
}: {
  api: ApiClient
  client: ChatApi
  chatId: string
  file: SessionFile
  publicLinks: boolean
  onClose: () => void
}) => {
  const [title, setTitle] = useState(file.name.replace(/\.[^.]+$/, ''))
  const [visibility, setVisibility] = useState(INSTANCE_DEFAULT)
  const [designSystem, setDesignSystem] = useState(NONE)
  const [error, setError] = useState<string | undefined>()
  const systems = useQuery({
    queryKey: NEW_ARTIFACT_KEYS.designSystems,
    queryFn: newArtifactApi(api).designSystems,
    retry: false,
    meta: { errorShownInline: true },
  })
  const publish = useMutation({
    mutationFn: () =>
      client.publishFile(chatId, file.path, {
        title: title.trim() || null,
        visibility: visibility === INSTANCE_DEFAULT ? null : visibility,
        design_system: designSystem === NONE ? null : designSystem,
      }),
    onSuccess: async (artifact) => {
      const link = artifact.url ?? ''
      const copied = link ? await copyText(link, { copied: null, failed: null }) : false
      toast.success(publishedText(link, copied), { timeout: 8000 })
      onClose()
    },
    onError: (failure) => setError(fileErrorMessage(failure, 'Could not publish.')),
    meta: { errorShownInline: true },
  })
  return (
    <DialogShell
      open
      title="Publish"
      body="Creates an Artifact at a stable link."
      initialFocusId="chat-publish-title"
      error={error}
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" disabled={publish.isPending} onClick={() => publish.mutate()}>
            {publish.isPending ? 'Publishing…' : 'Publish'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="chat-publish-title">Title</Label>
        <FormGroup.TextInput
          id="chat-publish-title"
          placeholder="Derived from the content when left blank"
          autoComplete="off"
          value={title}
          onValueChange={setTitle}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="chat-publish-visibility">Visibility</Label>
        <Select
          id="chat-publish-visibility"
          items={[
            { value: INSTANCE_DEFAULT, label: 'Instance default' },
            ...visibilityItems(publicLinks),
          ]}
          value={visibility}
          onValueChange={setVisibility}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="chat-publish-design-system">Design system</Label>
        <Select
          id="chat-publish-design-system"
          items={designSystemItems(systems.data?.data ?? [])}
          value={designSystem}
          onValueChange={setDesignSystem}
        />
        {systems.error && !systems.data ? (
          <Note
            tone="neutral"
            icon="danger"
            details={{ summary: 'Technical details', body: systems.error.message }}
            actions={[{ label: 'Retry', onClick: () => void systems.refetch() }]}
          >
            Could not load design systems, so only None is listed.
          </Note>
        ) : null}
      </FormGroup>
    </DialogShell>
  )
}
