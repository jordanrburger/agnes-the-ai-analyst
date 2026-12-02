import { Button, ButtonInline } from '@keboola/design'
import { useCallback, useEffect, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { CodeBlock, StateView } from '../../../patterns'
import { DialogShell } from '../../../patterns/DialogShell'
import type { EditStart } from '../DefinitionEditor'
import { useVersionYaml } from '../DefinitionTab'
import type { WorkflowShow } from '../types'
import { YAML_ONLY_HELP, type Control } from './fields'
import type { WorkflowEditor } from './useWorkflowEditor'

export interface YamlControls {
  text: string | null
  saved: string | undefined
  from: number
  blocked: string | null
  flush: () => void
  editAsYaml?: () => void
}

export function useYamlHandover({
  api,
  show,
  editor,
  onEditAsYaml,
}: {
  api: ApiClient
  show: WorkflowShow
  editor: Pick<WorkflowEditor, 'base' | 'from' | 'preview' | 'checking' | 'failure' | 'flush'>
  onEditAsYaml?: (start: Required<EditStart>) => void
}): YamlControls {
  const saved = useVersionYaml(api, show, editor.from > 0 ? editor.from : null)
  const [handing, setHanding] = useState(false)
  const { base, from, preview, checking, failure, flush } = editor
  const text = preview?.yaml ?? null
  const unavailable = failure !== null || saved.error !== null
  useEffect(() => {
    if (!handing) return
    if (unavailable || !onEditAsYaml) {
      setHanding(false)
      return
    }
    if (checking || text === null || saved.yaml === undefined) return
    setHanding(false)
    onEditAsYaml({ head: base, from, yaml: text, saved: saved.yaml })
  }, [handing, unavailable, onEditAsYaml, checking, text, saved.yaml, base, from])
  const editAsYaml = useCallback(() => {
    flush()
    setHanding(true)
  }, [flush])
  const blocked = failure
    ? 'Your changes could not be checked. Try again first.'
    : saved.error
      ? `Version ${from} could not be loaded. Try again in a moment.`
      : handing
        ? 'Checking your changes first…'
        : null
  return {
    text,
    saved: saved.yaml,
    from,
    blocked,
    flush,
    editAsYaml: onEditAsYaml ? editAsYaml : undefined,
  }
}

export function withYamlEdit(controls: Control[], editAsYaml: (() => void) | undefined): Control[] {
  if (!editAsYaml) return controls
  return controls.map((control) => {
    let found = false
    const fields = control.fields.map((field) => {
      if (field.kind !== 'readonly' || typeof field.help !== 'string') return field
      if (!field.help.endsWith(YAML_ONLY_HELP)) return field
      found = true
      return {
        ...field,
        help: (
          <>
            {field.help}{' '}
            <ButtonInline type="button" onClick={editAsYaml}>
              Edit as YAML
            </ButtonInline>
          </>
        ),
      }
    })
    return found ? { ...control, fields } : control
  })
}

export function YamlView({ controls, onClose }: { controls: YamlControls; onClose: () => void }) {
  const [comparing, setComparing] = useState(false)
  const { text, saved, from, editAsYaml, blocked } = controls
  const canCompare = text !== null && saved !== undefined && saved !== text
  const showDiff = comparing && canCompare
  return (
    <DialogShell
      open
      size="large"
      title="The definition as YAML"
      body={`Version ${from} with your unsaved changes, read-only.`}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Close
          </Button>
          {editAsYaml && (
            <Button
              type="button"
              variant="secondary"
              disabledReason={blocked ?? undefined}
              onClick={() => {
                onClose()
                editAsYaml()
              }}
            >
              Edit as YAML
            </Button>
          )}
        </>
      }
    >
      {text === null ? (
        <StateView state="loading" message="Checking your changes…" />
      ) : (
        <>
          {canCompare && (
            <span>
              <ButtonInline
                type="button"
                aria-pressed={showDiff}
                onClick={() => setComparing((on) => !on)}
              >
                {showDiff ? 'Hide changes' : `Show changes since version ${from}`}
              </ButtonInline>
            </span>
          )}
          <CodeBlock
            code={text}
            label={showDiff ? `Changes since version ${from}` : 'The definition with your changes'}
            compareTo={showDiff ? saved : undefined}
          />
        </>
      )}
    </DialogShell>
  )
}
