import { Button } from '@keboola/design'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import { SidePanel, StateView } from '../../../patterns'
import type { FormSections, FormValues } from '../../../patterns/FormPage'
import { stepKind, stepLabel, type Obj } from '../present'
import type { ContractView, Definition, EditOp, EditPreview, EditorCatalogue } from '../types'
import { BindingsSection, type BindingTools } from './BindingsSection'
import {
  catalogueKind,
  changedFields,
  initialValues,
  stepControls,
  workflowControls,
  type Control,
  type FieldChange,
} from './fields'
import { AskDesigner, type DesignerAsk } from './AskDesigner'
import { stepsOf } from './ops'
import { problemsAt, type PlacedIssue } from './problems'
import { readOnlyControls } from './readOnly'
import { withYamlEdit } from './YamlView'
import { shownControls, type StructurePanel } from './structure'

export type PanelTarget = { kind: 'workflow' } | { kind: 'step'; name: string; focus?: 'approval' }

export function targetKey(target: PanelTarget): string {
  return target.kind === 'workflow' ? 'workflow' : `step:${target.name}`
}

function sectionIdOf(target: PanelTarget): string {
  return target.kind === 'workflow' ? 'workflow-edit-workflow' : `workflow-edit-step-${target.name}`
}

function PanelForm({
  sectionId,
  title,
  controls,
  source,
  forms,
  focus,
  onChange,
}: {
  sectionId: string
  title: string
  controls: Control[]
  source: Obj
  forms: Pick<FormSections, 'body'>
  focus?: string
  onChange: (change: FieldChange) => void
}) {
  const emitted = useRef(new Map<string, FormValues>())
  const latest = useRef({ controls, source })
  latest.current = { controls, source }
  const onValuesChange = useCallback(
    (values: FormValues) => {
      const { controls: now, source: from } = latest.current
      for (const change of changedFields(now, values, from, emitted.current)) onChange(change)
    },
    [onChange],
  )
  const fields = useMemo(() => controls.flatMap((control) => control.fields), [controls])
  const values = useMemo(() => initialValues(controls, source), [controls, source])
  useEffect(() => {
    if (!focus) return
    const prefix = `${sectionId.replace(/[^A-Za-z0-9_-]/g, '-')}__`
    const element = document.getElementById(`${prefix}${focus}`)
    element?.scrollIntoView({ block: 'center' })
    element?.focus({ preventScroll: true })
  }, [focus, sectionId])
  return forms.body(
    {
      id: sectionId,
      title,
      fields,
      values,
      hideSubmit: true,
      onValuesChange,
      onSubmit: async () => {},
    },
    sectionId,
  )
}

export interface StepPanelEditor {
  preview: { definition: Definition; scope?: EditPreview['scope'] } | null
  revision: number
  apply: (op: EditOp) => void
}

export function StepPanel({
  target,
  editor,
  catalogue,
  contracts,
  placed,
  forms,
  catalogueState,
  onRetryCatalogue,
  onClose,
  onEditAsYaml,
  designer,
  structure,
  bindings,
  readOnly = false,
}: {
  target: PanelTarget
  editor: StepPanelEditor
  catalogue: EditorCatalogue | undefined
  contracts: ReadonlyMap<string, ContractView>
  placed: readonly PlacedIssue[]
  forms: Pick<FormSections, 'body'>
  catalogueState: 'pending' | 'failed' | 'ready'
  onRetryCatalogue?: () => void
  onClose: () => void
  onEditAsYaml?: () => void
  designer?: DesignerAsk
  structure?: StructurePanel
  bindings?: BindingTools
  readOnly?: boolean
}) {
  const definition = useMemo(() => editor.preview?.definition ?? {}, [editor.preview])
  const stepName = target.kind === 'step' ? target.name : null
  const body = useMemo(
    () => (stepName === null ? definition : stepsOf(definition).get(stepName)),
    [definition, stepName],
  )
  const kind = stepName !== null && body ? catalogueKind(stepKind(body)) : null
  const scope = stepName === null ? null : editor.preview?.scope?.[stepName]
  const controls = useMemo(() => {
    if (!catalogue || !body) return []
    const ctx = {
      definition,
      contracts,
      problems: (key: string) => problemsAt(placed, stepName, key),
      scope,
      bindings,
    }
    return kind === null
      ? workflowControls(catalogue, ctx)
      : shownControls(body, stepControls(catalogue, kind, body, ctx))
  }, [catalogue, body, kind, definition, contracts, placed, stepName, scope, bindings])
  const shown = useMemo(
    () =>
      readOnly
        ? readOnlyControls(controls, body ?? {}, definition)
        : withYamlEdit(controls, onEditAsYaml),
    [readOnly, controls, body, definition, onEditAsYaml],
  )
  const { apply } = editor
  const onChange = useCallback(
    (change: FieldChange) =>
      apply({ op: 'set', step: stepName, field: change.key, value: change.value ?? null }),
    [apply, stepName],
  )
  if (!body) return null
  const title = stepName === null ? 'Workflow' : stepLabel(stepName, body)
  const kindLabel = kind !== null ? (catalogue?.kinds[kind]?.label ?? 'Step') : null
  const subtitle =
    stepName === null ? 'Goal, how it starts, budget and limits' : `${kindLabel}, named ${stepName}`
  const sectionId = sectionIdOf(target)
  return (
    <SidePanel
      docked
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={title}
      subtitle={subtitle}
      closeLabel={stepName === null ? 'Close the workflow’s settings' : 'Close the step’s settings'}
      bar={
        designer && stepName !== null && !readOnly
          ? { buttons: <AskDesigner designer={designer} name={stepName} title={title} /> }
          : undefined
      }
    >
      {catalogueState === 'pending' ? (
        <StateView state="loading" message="Loading the fields…" />
      ) : catalogueState === 'failed' || !catalogue ? (
        <StateView
          state="failed"
          message="The fields could not be loaded."
          action={
            onRetryCatalogue ? (
              <Button type="button" variant="secondary" size="small" onClick={onRetryCatalogue}>
                Try again
              </Button>
            ) : undefined
          }
        />
      ) : (
        <PanelForm
          key={`${targetKey(target)}:${editor.revision}:${structure?.key ?? ''}`}
          sectionId={sectionId}
          title={title}
          controls={shown}
          source={body}
          forms={forms}
          focus={
            target.kind === 'step' && target.focus === 'approval' ? 'approval-mode' : undefined
          }
          onChange={onChange}
        />
      )}
      {catalogueState === 'ready' && !readOnly ? structure?.node : null}
      {stepName === null && bindings && catalogueState === 'ready' && !readOnly ? (
        <BindingsSection definition={definition} tools={bindings} placed={placed} />
      ) : null}
    </SidePanel>
  )
}
