import { Collapsible, FormGroup, Label, TextInput } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useId, type ReactNode } from 'react'
import { IdentitySection } from './IdentitySection'
import { addressHint, type BuilderAgent, type WorkingCopy } from '../agent-settings/model'

export interface ConfigPaneProps {
  agent: BuilderAgent
  isNew: boolean
  readOnly: boolean
  moreOpen: boolean
  onMoreOpenChange: (open: boolean) => void
  onEdit: <K extends keyof WorkingCopy>(field: K, value: WorkingCopy[K]) => void
  sections?: ReactNode
  banner?: ReactNode
  moreSections?: ReactNode
  children?: ReactNode
}

export function AddressField({ agent }: { agent: BuilderAgent }) {
  const id = useId()
  if (!agent.slug) return null
  return (
    <FormGroup>
      <Label htmlFor={id}>Address for scripts and the CLI</Label>
      <TextInput id={id} data-ag-field="address" value={agent.slug} readOnly />
      <FormGroup.Help>{addressHint(agent.status)}</FormGroup.Help>
    </FormGroup>
  )
}

export function ConfigPane({
  agent,
  isNew,
  readOnly,
  moreOpen,
  onMoreOpenChange,
  onEdit,
  sections,
  banner,
  moreSections,
  children,
}: ConfigPaneProps) {
  return (
    <>
      {banner}
      <IdentitySection number={1} agent={agent} readOnly={readOnly} onEdit={onEdit} />
      {sections}
      <Collapsible
        open={moreOpen}
        onOpenChange={onMoreOpenChange}
        className="builder-section builder-section--group"
        data-ag-more=""
      >
        <div className="builder-section__head">
          <Collapsible.Trigger className="builder-section__toggle">
            <h3>More settings</h3>
            <ChevronRight className="builder-section__chevron" aria-hidden />
          </Collapsible.Trigger>
        </div>
        <Collapsible.Content forceMount hidden={!moreOpen}>
          <div className="builder-section__body">
            {!isNew && <AddressField agent={agent} />}
            {moreSections}
            {isNew && (
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                Triggers, approvals, credentials and run limits are here once you save the draft.
              </p>
            )}
          </div>
        </Collapsible.Content>
      </Collapsible>
      {children}
    </>
  )
}
