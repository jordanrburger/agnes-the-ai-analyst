import { Alert, Button, TextInput, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import { SidePanel } from '../../patterns'

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,39}$/

export interface NewDesignSystemValues {
  slug: string
  name: string
  description: string | null
}

export interface NewDesignSystemPanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  busy: boolean
  error: string | null
  onSubmit: (values: NewDesignSystemValues) => void
}

export function NewDesignSystemPanel({
  open,
  onOpenChange,
  busy,
  error,
  onSubmit,
}: NewDesignSystemPanelProps) {
  const [slug, setSlug] = useState('')
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [wasOpen, setWasOpen] = useState(open)
  const slugId = useId()
  const nameId = useId()
  const descriptionId = useId()
  const slugValid = SLUG_PATTERN.test(slug)
  const canSubmit = slugValid && name.trim() !== '' && !busy

  if (open !== wasOpen) {
    setWasOpen(open)
    if (!open) {
      setSlug('')
      setName('')
      setDescription('')
    }
  }

  return (
    <SidePanel
      open={open}
      onOpenChange={onOpenChange}
      title="New design system"
      subtitle="Creates an empty design system. Push a bundle version onto it afterwards."
      footer={
        <>
          <Button type="button" variant="secondary" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            disabled={!canSubmit}
            onClick={() =>
              onSubmit({ slug, name: name.trim(), description: description.trim() || null })
            }
          >
            Create
          </Button>
        </>
      }
    >
      {error && (
        <Alert variant="error" role="alert">
          {error}
        </Alert>
      )}
      <div className="ds-drawer__field">
        <label htmlFor={slugId}>Slug</label>
        <TextInput
          id={slugId}
          value={slug}
          onValueChange={setSlug}
          placeholder="acme-brand"
          required
        />
        <p className="sub">Lowercase letters, digits and hyphens.</p>
      </div>
      <div className="ds-drawer__field">
        <label htmlFor={nameId}>Name</label>
        <TextInput id={nameId} value={name} onValueChange={setName} placeholder="Acme brand" />
      </div>
      <div className="ds-drawer__field">
        <label htmlFor={descriptionId}>Description</label>
        <Textarea
          id={descriptionId}
          value={description}
          onValueChange={setDescription}
          maxRows={3}
        />
      </div>
    </SidePanel>
  )
}
