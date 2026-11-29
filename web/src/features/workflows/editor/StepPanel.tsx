import { useMemo } from 'react'
import { SidePanel, type OverflowMenuItem } from '../../../patterns'
import type { FormSections } from '../../../patterns/FormPage'
import { stepKind, str } from '../present'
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
  const body = useMemo(
    () => (stepName === null ? definition : stepsOf(definition).get(stepName)),
    [definition, stepName],
  )
  const kind = stepName !== null && body ? catalogueKind(stepKind(body)) : null
  if (!body) return null
  const words = part === null ? null : PANEL_WORDS[part]
  const heading = headingOf(target, body)
  const contract = contracts.get(str(body.call) || str(body.action))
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
