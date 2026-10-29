import { Collapsible, FormGroup, Label, TextInput } from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useId, useState, type ReactNode } from 'react'
import { IdentitySection } from './IdentitySection'
import { addressHint, type BuilderAgent, type WorkingCopy } from './model'

export interface ConfigPaneProps {
  agent: BuilderAgent
  isNew: boolean
  readOnly: boolean
  moreOpenByDefault: boolean
  onEdit: <K extends keyof WorkingCopy>(field: K, value: WorkingCopy[K]) => void
  sections?: ReactNode
  moreSections?: ReactNode
  children?: ReactNode
}

function AddressField({ agent }: { agent: BuilderAgent }) {
  const id = useId()
  if (!agent.slug) return null
  return (
    <FormGroup>
      <Label htmlFor={id}>Address for scripts and the CLI</Label>
      <TextInput id={id} value={agent.slug} readOnly />
      <FormGroup.Help>{addressHint(agent.status)}</FormGroup.Help>
    </FormGroup>
  )
}

export function ConfigPane({
  agent,
  isNew,
  readOnly,
  moreOpenByDefault,
  onEdit,
  sections,
  moreSections,
  children,
}: ConfigPaneProps) {
  const [moreOpen, setMoreOpen] = useState(moreOpenByDefault)
  return (
    <>
      <IdentitySection number={1} agent={agent} readOnly={readOnly} onEdit={onEdit} />
      {sections}
      <Collapsible open={moreOpen} onOpenChange={setMoreOpen} className="builder-section">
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
