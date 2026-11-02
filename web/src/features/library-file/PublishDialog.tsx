import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Note } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { FileClient } from './api'
import type { PublishBody } from './types'

const DEFAULT = '__default__'
const NONE = '__none__'

export interface PublishDialogProps {
  client: FileClient
  filename: string
  publicLinks: boolean
  busy: boolean
  onCancel: () => void
  onPublish: (body: PublishBody) => void
}

export const PublishDialog = ({
  client,
  filename,
  publicLinks,
  busy,
  onCancel,
  onPublish,
}: PublishDialogProps) => {
  const [title, setTitle] = useState(filename)
  const [visibility, setVisibility] = useState(DEFAULT)
  const [design, setDesign] = useState(NONE)
  const designs = useQuery({
    queryKey: ['library-file', 'design-systems'],
    queryFn: () => client.designSystems(),
    retry: false,
    meta: { errorShownInline: true },
  })
  const visibilityItems = [
    { value: DEFAULT, label: 'Instance default' },
    { value: 'instance', label: 'Instance — everyone signed in (per sharing)' },
    ...(publicLinks ? [{ value: 'public', label: 'Public — anyone with the link' }] : []),
  ]
  const designItems = [{ value: NONE, label: 'None' }, ...(designs.data ?? [])]
  return (
    <DialogShell
      open
      title="Publish"
      body="Creates an Artifact at a stable link."
      initialFocusId="lfd-pub-title"
      onDismiss={busy ? () => {} : onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            onClick={() =>
              onPublish({
                title: title.trim() || null,
                visibility: visibility === DEFAULT ? null : visibility,
                design_system: design === NONE ? null : design,
              })
            }
          >
            {busy ? 'Publishing…' : 'Publish'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="lfd-pub-title">Title</Label>
        <TextInput
          id="lfd-pub-title"
          placeholder="Derived from the content when left blank"
          value={title}
          onValueChange={setTitle}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="lfd-pub-visibility">Visibility</Label>
        <Select
          id="lfd-pub-visibility"
          items={visibilityItems}
          value={visibility}
          onValueChange={(value) => value && setVisibility(String(value))}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="lfd-pub-design-system">Design system</Label>
        <Select
          id="lfd-pub-design-system"
          items={designItems}
          value={design}
          onValueChange={(value) => value && setDesign(String(value))}
        />
        {designs.error && !designs.data ? (
          <Note
            tone="neutral"
            icon="danger"
            details={{ summary: 'Technical details', body: designs.error.message }}
            actions={[{ label: 'Retry', onClick: () => void designs.refetch() }]}
          >
            Could not load design systems, so only None is listed.
          </Note>
        ) : null}
      </FormGroup>
    </DialogShell>
  )
}
