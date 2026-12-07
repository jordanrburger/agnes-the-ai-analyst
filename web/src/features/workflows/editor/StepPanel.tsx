import { useMemo, type ReactNode } from 'react'
import { SidePanel, type OverflowMenuItem } from '../../../patterns'
import type { FormSections } from '../../../patterns/FormPage'
import { stepKind, str, type Obj } from '../present'
import type { ContractView, EditorCatalogue, WorkflowCheck } from '../types'
import type { BindingTools } from './BindingsSection'
import { catalogueKind, type AppJobChoices } from './fields'
import type { ToolGaps } from './agentTools'
import type { DataSourceChoices } from './agentData'
import type { ConnectionToolChoices } from './connectionTools'
import type { AgentAnswer } from './stepBudget'
import { stepsOf } from './ops'
import type { PlacedIssue } from './problems'
import type { StructurePanel } from './structure'
import {
  headingOf,
  PANEL_WORDS,
  StepFields,
  type PanelTarget,
  type StepPanelEditor,
} from './StepFields'

export { targetKey, type PanelTarget, type StepPanelEditor } from './StepFields'

export function stepKindWords(
  target: PanelTarget,
  body: Obj,
  catalogue: EditorCatalogue | undefined,
  contracts: ReadonlyMap<string, ContractView>,
): string {
  if (target.kind !== 'step') return PANEL_WORDS[target.kind].subtitle
  const kind = catalogueKind(stepKind(body))
  const contract = contracts.get(str(body.call) || str(body.action))
  const kindLabel = catalogue?.kinds[kind]?.label ?? 'Step'
  if (kind === 'call' || stepKind(body) === 'call')
    return contract?.service ? `${contract.service} action` : 'Action'
  return /\b(step|action)$/i.test(kindLabel) ? kindLabel : `${kindLabel} step`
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
  footer,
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
  footer?: ReactNode
}) {
  const definition = useMemo(() => editor.preview?.definition ?? {}, [editor.preview])
  const stepName = target.kind === 'step' ? target.name : null
  const part = target.kind === 'step' ? null : target.kind
  const body = useMemo(
    () => (stepName === null ? definition : stepsOf(definition).get(stepName)),
    [definition, stepName],
  )
  if (!body) return null
  const words = part === null ? null : PANEL_WORDS[part]
  const heading = headingOf(target, body)
  const kindWords = stepKindWords(target, body, catalogue, contracts)
  const subtitle = stepName === null ? words?.subtitle : <span title={stepName}>{kindWords}</span>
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
      footer={footer}
      closeLabel={
        words?.close ??
        (stepName === null ? 'Close the workflow’s settings' : 'Close the step’s settings')
      }
    >
      <StepFields
        target={target}
        editor={editor}
        catalogue={catalogue}
        contracts={contracts}
        placed={placed}
        forms={forms}
        catalogueState={catalogueState}
        onRetryCatalogue={onRetryCatalogue}
        onEditAsYaml={onEditAsYaml}
        structure={structure}
        bindings={bindings}
        readOnly={readOnly}
        instance={instance}
        appJobs={appJobs}
        problemChecks={problemChecks}
        onOpenSettings={onOpenSettings}
        connectionTools={connectionTools}
        toolGaps={toolGaps}
        agentAnswers={agentAnswers}
        dataSources={dataSources}
        boundNames={boundNames}
      />
    </SidePanel>
  )
}
