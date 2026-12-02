import { FormGroup, Label, Textarea, TextInput, ToggleGroup } from '@keboola/design'
import { useId } from 'react'
import { Note } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import { NAME_MAX, ROLE_MAX, TONE_LABEL, TONES, type BuilderAgent, type WorkingCopy } from './model'
import { useSectionLink } from './sectionLink'
import { builderRetired } from '../agents-list/model'

export interface IdentitySectionProps {
  number: number
  agent: BuilderAgent
  readOnly: boolean
  onEdit: <K extends keyof WorkingCopy>(field: K, value: WorkingCopy[K]) => void
  toneOnly?: boolean
}

export function IdentitySection({
  number,
  agent,
  readOnly,
  onEdit,
  toneOnly = false,
}: IdentitySectionProps) {
  const link = useSectionLink('identity')
  const ids = {
    role: useId(),
    instructions: useId(),
    tone: useId(),
    greeting: useId(),
    name: useId(),
  }
  const help = {
    role: useId(),
    instructions: useId(),
    tone: useId(),
    greeting: useId(),
    name: useId(),
  }
  const bound = agent.prompt_binding
  return (
    <BuilderSection
      {...link}
      number={number}
      title={toneOnly ? 'Tone and greeting' : 'Identity'}
      summary={
        toneOnly
          ? (TONE_LABEL[agent.tone as keyof typeof TONE_LABEL] ?? agent.tone)
          : `${agent.name.trim() || 'Unnamed'} · ${agent.tone}`
      }
    >
      {toneOnly ? null : (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Who it is and how it behaves.</p>
      )}
      {toneOnly ? null : (
        <>
          <FormGroup>
            <Label htmlFor={ids.role}>Role</Label>
            <TextInput
              id={ids.role}
              aria-describedby={help.role}
              data-ag-field="role"
              value={agent.role}
              maxLength={ROLE_MAX}
              readOnly={readOnly}
              placeholder="e.g. Answers revenue questions from our governed metrics."
              onValueChange={(value) => onEdit('role', value)}
            />
            <FormGroup.Help id={help.role}>
              One line, for people choosing the agent; the agent never sees it.
            </FormGroup.Help>
          </FormGroup>
          <FormGroup>
            <Label htmlFor={ids.instructions}>
              {bound ? 'Instructions — managed in the template repository' : 'Instructions'}
            </Label>
            <Textarea
              id={ids.instructions}
              aria-describedby={help.instructions}
              data-ag-field="instructions"
              value={agent.instructions}
              readOnly={readOnly || !!bound}
              minRows={6}
              maxRows={20}
              placeholder="e.g. Always use canonical metric definitions. Cite the table you queried. Never invent numbers."
              onValueChange={(value) => onEdit('instructions', value)}
            />
            <FormGroup.Help id={help.instructions}>
              {bound
                ? `Bound to ${bound.git_path} in the template repository — edit it there. Ask an admin to unbind it to edit here.`
                : 'What it should do, and what it should avoid.'}
            </FormGroup.Help>
          </FormGroup>
        </>
      )}
      <FormGroup>
        <Label id={ids.tone}>Tone</Label>
        <ToggleGroup
          type="single"
          aria-labelledby={ids.tone}
          aria-describedby={help.tone}
          data-ag-field="tone"
          value={agent.tone}
          disabled={readOnly}
          onValueChange={(value: string) => value && onEdit('tone', value)}
        >
          {TONES.map((tone) => (
            <ToggleGroup.Item key={tone} value={tone}>
              {TONE_LABEL[tone]}
            </ToggleGroup.Item>
          ))}
        </ToggleGroup>
        <FormGroup.Help id={help.tone}>How the agent speaks.</FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={ids.greeting}>Greeting</Label>
        <Textarea
          id={ids.greeting}
          aria-describedby={help.greeting}
          data-ag-field="greeting"
          value={agent.greeting}
          readOnly={readOnly}
          minRows={2}
          placeholder="Hi, I'm …"
          onValueChange={(value) => onEdit('greeting', value)}
        />
        <FormGroup.Help id={help.greeting}>
          Its first line; the agent knows it opened with it.
        </FormGroup.Help>
      </FormGroup>
      {toneOnly ? null : (
        <>
          <FormGroup>
            <Label htmlFor={ids.name}>Name</Label>
            <TextInput
              id={ids.name}
              aria-describedby={help.name}
              data-ag-field="name"
              value={agent.name}
              maxLength={NAME_MAX}
              readOnly={readOnly}
              placeholder="e.g. Revenue Analyst"
              onValueChange={(value) => onEdit('name', value)}
            />
            <FormGroup.Help id={help.name}>
              {builderRetired()
                ? 'Shown in the agents list and its chat.'
                : 'Last, once you know what it is.'}
            </FormGroup.Help>
          </FormGroup>
          <Note tone="neutral">
            Instructions replace the default analyst prompt. Agnes still adds its own rules for
            reading data safely, so write who the agent is and what it does, not those.
          </Note>
        </>
      )}
    </BuilderSection>
  )
}
