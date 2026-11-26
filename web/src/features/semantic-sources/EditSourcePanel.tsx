import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { SidePanel, StateView } from '../../patterns'
import { ModelPicker, SyncIntervalField } from './ModelPicker'
import { sameSettings, settingsBody, settingsFromSource } from './modelSelection'
import type {
  ModelSettings,
  SemanticPreviewRequest,
  SemanticSource,
  SemanticSourcePreview,
  UpdateSemanticSourceRequest,
} from './types'

export interface EditSourcePanelProps {
  source: SemanticSource | null
  saving: boolean
  loadPreview: (body: SemanticPreviewRequest) => Promise<SemanticSourcePreview>
  onClose: () => void
  onSave: (id: string, body: UpdateSemanticSourceRequest) => void
}

export function PreviewState({
  query,
  settings,
  disabled,
  onChange,
}: {
  query: {
    isPending: boolean
    isError: boolean
    error: unknown
    data?: SemanticSourcePreview
    refetch: () => unknown
  }
  settings: ModelSettings
  disabled?: boolean
  onChange: (settings: ModelSettings) => void
}) {
  if (query.isPending)
    return <StateView state="loading" message="Reading the models this source sees…" />
  if (query.isError || !query.data)
    return (
      <StateView
        state="failed"
        message={`Could not read the models: ${humanError(query.error)}. Check the source's settings, then try again.`}
        action={
          <Button type="button" variant="secondary" onClick={() => query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  return (
    <ModelPicker preview={query.data} settings={settings} disabled={disabled} onChange={onChange} />
  )
}

export function EditSourcePanel({
  source,
  saving,
  loadPreview,
  onClose,
  onSave,
}: EditSourcePanelProps) {
  const [shown, setShown] = useState<SemanticSource | null>(null)
  const [name, setName] = useState('')
  const [settings, setSettings] = useState<ModelSettings>(() =>
    settingsFromSource(source ?? ({} as SemanticSource)),
  )
  if (source !== null && source.id !== shown?.id) {
    setShown(source)
    setName(source.name || '')
    setSettings(settingsFromSource(source))
  }

  const preview = useQuery({
    queryKey: ['semantic-source-preview', source?.id],
    queryFn: () => loadPreview({ source_id: source?.id }),
    enabled: source !== null,
    retry: false,
    staleTime: 60_000,
  })

  const saved = source ? settingsFromSource(source) : settings
  const dirty =
    source !== null && (name.trim() !== (source.name || '') || !sameSettings(saved, settings))

  const save = () => {
    if (!source) return
    const body: UpdateSemanticSourceRequest = { ...settingsBody(settings, null) }
    if (name.trim() && name.trim() !== source.name) body.name = name.trim()
    onSave(source.id, body)
  }

  return (
    <SidePanel
      open={source !== null}
      onOpenChange={(next) => {
        if (!next) {
          setShown(null)
          onClose()
        }
      }}
      dirty={dirty}
      size="wide"
      title={source ? `Edit ${source.name || source.id}` : 'Edit semantic source'}
      subtitle="Choose which models this source syncs, what it leaves out of them, and how often it syncs."
      footer={
        <>
          <Button
            type="button"
            variant="invisible"
            disabled={saving}
            onClick={() => {
              setShown(null)
              onClose()
            }}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="primary"
            onClick={save}
            disabled={saving}
            disabledReason={!dirty ? 'Nothing has changed yet.' : undefined}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <FormGroup>
          <Label htmlFor="edit-source-name">Name</Label>
          <TextInput
            id="edit-source-name"
            value={name}
            onValueChange={setName}
            autoComplete="off"
          />
        </FormGroup>
        <SyncIntervalField
          id="edit-source-interval"
          value={settings.sync_interval_hours}
          disabled={saving}
          onChange={(hours) => setSettings({ ...settings, sync_interval_hours: hours })}
        />
        <PreviewState
          query={preview}
          settings={settings}
          disabled={saving}
          onChange={setSettings}
        />
      </div>
    </SidePanel>
  )
}
