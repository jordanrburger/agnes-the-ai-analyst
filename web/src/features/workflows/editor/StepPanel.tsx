import { Button, ButtonInline } from '@keboola/design'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Note,
  ResourcePicker,
  SidePanel,
  SidePanelSection,
  StateView,
  type OverflowMenuItem,
  type PickerItem,
} from '../../../patterns'
import type { FormSections, FormValues } from '../../../patterns/FormPage'
import { humanize, stepKind, stepLabel, str, type Obj } from '../present'
import type {
  ContractView,
  Definition,
  EditOp,
  EditPreview,
  EditorCatalogue,
  WorkflowCheck,
} from '../types'
import { BindingsSection, type BindingTools } from './BindingsSection'
import {
  approvalFixValue,
  catalogueKind,
  changedFields,
  initialValues,
  stepControls,
  stepGroups,
  workflowControls,
  workflowGroups,
  type AppJobChoices,
  type ApprovalFix,
  type Control,
  type FieldChange,
} from './fields'
import type { ToolGaps } from './agentTools'
import type { DataSourceChoices } from './agentData'
import type { ConnectionToolChoices } from './connectionTools'
import type { AgentAnswer } from './stepBudget'
import { quietHelp } from './fieldHelp'
import { stepsOf, stepTitles } from './ops'
import { problemsAt, type PlacedIssue } from './problems'
import { readOnlyControls } from './readOnly'
import { useRemovedWithAnswer } from './removedWithAnswer'
import { withYamlEdit } from './YamlView'
import { shownControls, type StructurePanel } from './structure'

const PERSON_APPROVAL = 'approval_person_required'

export type PanelTarget =
  | { kind: 'start' }
  | { kind: 'settings' }
  | { kind: 'step'; name: string; focus?: 'approval' }

export function targetKey(target: PanelTarget): string {
  return target.kind === 'step' ? `step:${target.name}` : target.kind
}

function sectionIdOf(target: PanelTarget): string {
  return target.kind === 'step'
    ? `workflow-edit-step-${target.name}`
    : `workflow-edit-${target.kind}`
}

const PANEL_WORDS = {
  start: {
    title: 'Starts',
    subtitle: 'How a run starts',
    close: 'Close how the workflow starts',
  },
  settings: {
    title: 'Workflow settings',
    subtitle: 'Goal, run limits and the values its steps use',
    close: 'Close the workflow settings',
  },
} as const

function scrollerOf(element: HTMLElement | null): HTMLElement | null {
  for (let node = element?.parentElement ?? null; node; node = node.parentElement) {
    const overflow = getComputedStyle(node).overflowY
    if ((overflow === 'auto' || overflow === 'scroll') && node.scrollHeight > node.clientHeight)
      return node
  }
  return null
}

function PanelForm({
  sectionId,
  title,
  controls,
  source,
  forms,
  focus,
  titles,
  onChange,
}: {
  sectionId: string
  title: string
  controls: Control[]
  source: Obj
  forms: Pick<FormSections, 'body'>
  focus?: string
  titles: ReadonlyMap<string, string>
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
  const plain = useMemo(() => controls.flatMap((control) => control.fields), [controls])
  const fields = useMemo(() => quietHelp(plain, titles), [plain, titles])
  const values = useMemo(() => initialValues(controls, source), [controls, source])
  const shape = fields.map((field) => field.name).join('|')
  useEffect(() => {
    if (!focus) return
    const prefix = `${sectionId.replace(/[^A-Za-z0-9_-]/g, '-')}__`
    const element = document.getElementById(`${prefix}${focus}`)
    const scroller = scrollerOf(element)
    if (element && scroller) {
      const offset = element.getBoundingClientRect().top - scroller.getBoundingClientRect().top
      scroller.scrollTop += offset - scroller.clientHeight / 4
    } else element?.scrollIntoView({ block: 'nearest' })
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
    `${sectionId}:${shape}`,
  )
}

function tablePickerEmpty(choices: DataSourceChoices): string {
  if (choices.tables.state === 'failed')
    return 'The tables you can read could not be loaded. Close this and try again.'
  if (choices.tables.state === 'loading')
    return 'The tables you can read are still on their way. Try again in a moment.'
  return 'There is no table you can read yet. Upload a file in the Library, or ask an admin for data.'
}

export interface StepPanelEditor {
  preview: {
    definition: Definition
    scope?: EditPreview['scope']
    nextRuns?: readonly string[]
  } | null
  revision: number
  apply: (op: EditOp) => void
  applyGroup?: (ops: readonly EditOp[], key: object) => void
  applyTogether?: (run: () => void) => void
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
  structure,
  menu,
  bindings,
  readOnly = false,
  overlay = false,
  instance = false,
  appJobs,
  problemChecks,
  onOpenSettings,
  connectionTools,
  toolGaps,
  agentAnswers,
  dataSources,
  boundNames,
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
  structure?: StructurePanel
  menu?: OverflowMenuItem[]
  bindings?: BindingTools
  readOnly?: boolean
  overlay?: boolean
  instance?: boolean
  appJobs?: AppJobChoices
  problemChecks?: readonly WorkflowCheck[]
  onOpenSettings?: () => void
  connectionTools?: ConnectionToolChoices
  toolGaps?: ToolGaps
  agentAnswers?: ReadonlyMap<string, AgentAnswer>
  dataSources?: DataSourceChoices
  boundNames?: ReadonlyMap<string, string>
}) {
  const definition = useMemo(() => editor.preview?.definition ?? {}, [editor.preview])
  const stepName = target.kind === 'step' ? target.name : null
  const part = target.kind === 'step' ? null : target.kind
  const nextRuns = editor.preview?.nextRuns
  const body = useMemo(
    () => (stepName === null ? definition : stepsOf(definition).get(stepName)),
    [definition, stepName],
  )
  const kind = stepName !== null && body ? catalogueKind(stepKind(body)) : null
  const scope = stepName === null ? null : editor.preview?.scope?.[stepName]
  const { applyGroup } = editor
  const approvalFix = useMemo((): ApprovalFix | undefined => {
    if (stepName === null || !body || readOnly || !applyGroup) return undefined
    if (!placed.some((entry) => entry.step === stepName && entry.code === PERSON_APPROVAL))
      return undefined
    const fix = approvalFixValue(
      definition,
      body,
      contracts.get(str(body.call) || str(body.action)),
    )
    if (!fix) return undefined
    return {
      label: `Ask ${humanize(fix.who)} to approve`,
      run: () =>
        applyGroup([{ op: 'set', step: stepName, field: 'approval', value: fix.value }], {}),
    }
  }, [stepName, body, readOnly, applyGroup, placed, definition, contracts])
  const [picking, setPicking] = useState<((item: PickerItem | null) => void) | null>(null)
  const pickTable = useMemo(
    () =>
      dataSources && !readOnly
        ? () => new Promise<PickerItem | null>((resolve) => setPicking(() => resolve))
        : undefined,
    [dataSources, readOnly],
  )
  const controls = useMemo(() => {
    if (!catalogue || !body) return []
    const ctx = {
      definition,
      contracts,
      problems: (key: string) => problemsAt(placed, stepName, key),
      scope,
      bindings,
      instance,
      appJobs,
      nextRuns,
      approvalFix,
      connectionTools,
      toolGaps,
      agentAnswers,
      dataSources,
      pickTable,
      readOnly,
    }
    return kind === null
      ? workflowControls(catalogue, ctx)
      : shownControls(body, stepControls(catalogue, kind, body, ctx))
  }, [
    catalogue,
    body,
    kind,
    definition,
    contracts,
    placed,
    stepName,
    scope,
    bindings,
    instance,
    appJobs,
    nextRuns,
    approvalFix,
    connectionTools,
    toolGaps,
    agentAnswers,
    dataSources,
    pickTable,
    readOnly,
  ])
  const groups = useMemo(() => {
    const shown = readOnly
      ? readOnlyControls(controls, body ?? {}, definition)
      : withYamlEdit(controls, onEditAsYaml)
    if (kind === null) return workflowGroups(shown, part ?? 'start')
    return stepGroups(shown, catalogue?.kinds[kind]?.fields ?? [])
  }, [readOnly, controls, body, definition, onEditAsYaml, kind, catalogue, part])
  const titles = useMemo(() => stepTitles(definition), [definition])
  const { apply, applyTogether } = editor
  const onChange = useCallback(
    (change: FieldChange) => {
      const run = () => {
        for (const next of [change, ...(change.also ?? [])])
          apply({ op: 'set', step: stepName, field: next.key, value: next.value ?? null })
      }
      if (change.also && applyTogether) applyTogether(run)
      else run()
    },
    [apply, applyTogether, stepName],
  )
  const removed = useRemovedWithAnswer(body, onChange)
  if (!body) return null
  const words = part === null ? null : PANEL_WORDS[part]
  const heading = stepName === null ? (words?.title ?? 'Workflow') : stepLabel(stepName, body)
  const contract = body ? contracts.get(str(body.call) || str(body.action)) : undefined
  const kindLabel = kind !== null ? (catalogue?.kinds[kind]?.label ?? 'Step') : null
  const kindWords =
    kind === 'call' || (kind !== null && stepKind(body) === 'call')
      ? contract?.service
        ? `${contract.service} action`
        : 'Action'
      : kindLabel && /\b(step|action)$/i.test(kindLabel)
        ? kindLabel
        : `${kindLabel} step`
  const subtitle = stepName === null ? words?.subtitle : <span title={stepName}>{kindWords}</span>
  const sectionId = sectionIdOf(target)
  return (
    <SidePanel
      docked={!overlay}
      modeless={overlay}
      size={overlay ? 'narrow' : undefined}
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      title={heading}
      subtitle={subtitle}
      bar={menu && menu.length > 0 ? { menu } : undefined}
      closeLabel={
        words?.close ??
        (stepName === null ? 'Close the workflow’s settings' : 'Close the step’s settings')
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
        <>
          {problemChecks && problemChecks.length > 0 ? (
            <Note
              items={problemChecks.map((check, index) => ({
                id: `readiness:${index}:${check.code}`,
                tone: 'danger' as const,
                title: check.message,
                detail: check.fix_text ?? undefined,
              }))}
            />
          ) : null}
          {removed.note}
          {groups.map((group) => {
            const form = (
              <PanelForm
                key={`${targetKey(target)}:${group.id}:${editor.revision}:${structure?.key ?? ''}`}
                sectionId={group.title === null ? sectionId : `${sectionId}-${group.id}`}
                title={group.title ?? heading}
                controls={group.controls}
                source={body}
                forms={forms}
                focus={
                  group.title === null && target.kind === 'step' && target.focus === 'approval'
                    ? 'approval-mode'
                    : undefined
                }
                titles={titles}
                onChange={removed.onChange}
              />
            )
            return group.title === null ? (
              form
            ) : (
              <SidePanelSection key={group.id} title={group.title} description={group.description}>
                {form}
              </SidePanelSection>
            )
          })}
        </>
      )}
      {catalogueState === 'ready' && !readOnly ? structure?.node : null}
      {part === 'start' && catalogueState === 'ready' && onOpenSettings ? (
        <ButtonInline type="button" onClick={onOpenSettings}>
          Workflow settings
        </ButtonInline>
      ) : null}
      {part === 'settings' && catalogueState === 'ready' ? (
        <BindingsSection
          definition={definition}
          tools={readOnly ? undefined : bindings}
          placed={placed}
          names={boundNames}
        />
      ) : null}
      {pickTable && dataSources ? (
        <ResourcePicker
          open={picking !== null}
          title="Insert a table"
          kinds={[
            { key: 'table', label: 'Tables', glyph: 'table', items: dataSources.tables.items },
          ]}
          noun={{ one: 'table', other: 'tables' }}
          single
          empty={tablePickerEmpty(dataSources)}
          source="workflow-query-table"
          submitLabel={() => 'Insert it'}
          onSubmit={(chosen) => {
            picking?.(chosen[0] ?? null)
            setPicking(null)
          }}
          onDismiss={() => {
            picking?.(null)
            setPicking(null)
          }}
        />
      ) : null}
    </SidePanel>
  )
}
