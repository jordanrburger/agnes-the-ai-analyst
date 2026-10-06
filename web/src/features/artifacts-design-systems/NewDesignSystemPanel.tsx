import { Button, TextInput, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import { copyText } from '../wallet/ui/copy'
import { SidePanel } from '../../patterns'

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]{1,39}$/

export const AI_PROMPT =
  'Build an Agnes design system from our brand guidelines and our codebase. Follow the artifact-publisher skill, create it with agnes design-system create, then push the bundle as a version with agnes design-system version <slug> bundle.json (POST /api/design-systems/{ref}/versions).'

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
  instanceName: string
  onCopied: (ok: boolean) => void
  onSubmit: (values: NewDesignSystemValues) => void
}

export function NewDesignSystemPanel({
  open,
  onOpenChange,
  busy,
  error,
  instanceName,
  onCopied,
  onSubmit,
}: NewDesignSystemPanelProps) {
  const [slug, setSlug] = useState('')
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [wasOpen, setWasOpen] = useState(open)
  const slugId = useId()
  const nameId = useId()
  const descriptionId = useId()
  const promptId = useId()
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
      subtitle={`A design system is best built with an AI agent: Claude Code, Codex or the ${instanceName} chat. Give it your brand guidelines or your codebase and it drafts the tokens and components.`}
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
      <div className="ds-drawer__field">
        <label htmlFor={promptId}>Prompt to give your agent</label>
        <Textarea id={promptId} value={AI_PROMPT} readOnly maxRows={6} />
      </div>
      <Button
        type="button"
        variant="primary"
        onClick={() =>
          copyText(AI_PROMPT).then(
            () => onCopied(true),
            () => onCopied(false),
          )
        }
      >
        Copy prompt
      </Button>
      <h4 className="csg-or">Or create an empty one</h4>
      <p className="sub">
        Creates an empty design system. Push a bundle version onto it afterwards.
      </p>
      {error && (
        <p className="pub-dialog__err" role="alert">
          {error}
        </p>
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
