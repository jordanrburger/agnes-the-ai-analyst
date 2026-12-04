import { FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { BuilderSection } from '../../patterns/BuilderShell'
import { FieldMark } from './FieldMark'
import { FieldProblem } from './FieldProblem'
import { HintedField } from './HintedField'
import { problemText } from './problemText'
import { descriptionCount, nameState } from './model'
import { TYPES } from './types'
import { fieldId, type SkillBuilder } from './useSkillBuilder'

const NO_CATEGORY = '__none__'

export function IdentitySection({ builder }: { builder: SkillBuilder }) {
  const { type, draft, floors, problems, categories, open, setOpen, edit, setCategory } = builder
  if (!type) return null
  const config = TYPES[type]
  const name = nameState(type, draft.name, problemText(problems, 'name') !== '')
  return (
    <BuilderSection
      number={1}
      title="Identity"
      summary={draft.name || 'Unnamed'}
      open={open.identity}
      onOpenChange={(identity) => setOpen((now) => ({ ...now, identity }))}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        When someone should reach for it — and, last, what to call it.
      </p>
      <FormGroup>
        <HintedField
          label="Description"
          required
          note={config.descNote}
          hint={descriptionCount(draft, floors)}
        >
          <Textarea
            id={fieldId('description')}
            minRows={2}
            value={draft.description}
            placeholder={config.descPlaceholder}
            state={problemText(problems, 'description') ? 'error' : undefined}
            onValueChange={(value) => edit('description', value)}
          />
        </HintedField>
        {type === 'skill' && (
          <FormGroup.Help>
            Compatible clients see this description before reading the instructions. Name the task
            and sources the skill covers.
          </FormGroup.Help>
        )}
        <FieldProblem problems={problems} field="description" />
      </FormGroup>
      {type === 'skill' && (
        <>
          <FormGroup>
            <HintedField
              label="What it does"
              required={false}
              hint="One sentence about the outcome, for the people who'll use it"
            >
              <TextInput
                id={fieldId('what_it_does')}
                value={draft.what_it_does}
                maxLength={120}
                autoComplete="off"
                onChange={(event) => edit('what_it_does', event.target.value)}
              />
            </HintedField>
          </FormGroup>
          <FormGroup>
            <HintedField
              label="Try asking"
              required={false}
              hint="An example question someone could ask an agent"
            >
              <TextInput
                id={fieldId('try_asking')}
                value={draft.try_asking}
                maxLength={200}
                autoComplete="off"
                onChange={(event) => edit('try_asking', event.target.value)}
              />
            </HintedField>
          </FormGroup>
        </>
      )}
      <FormGroup>
        <Label htmlFor={fieldId('category')}>
          Category <FieldMark required={false} />
        </Label>
        <Select
          id={fieldId('category')}
          items={[
            { value: NO_CATEGORY, label: '— none —' },
            ...categories.map((category) => ({ value: category, label: category })),
          ]}
          value={
            draft.category && categories.includes(draft.category) ? draft.category : NO_CATEGORY
          }
          onValueChange={(value) => setCategory(!value || value === NO_CATEGORY ? '' : value)}
        />
        <FieldProblem problems={problems} field="category" />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={fieldId('name')}>
          Name <FieldMark required /> — lowercase-hyphenated handle
        </Label>
        <TextInput
          id={fieldId('name')}
          value={draft.name}
          placeholder={config.namePlaceholder}
          maxLength={64}
          autoComplete="off"
          spellCheck={false}
          aria-invalid={name.error || problemText(problems, 'name') ? true : undefined}
          onChange={(event) => edit('name', event.target.value)}
        />
        {name.error ? (
          <FormGroup.Error>{name.message}</FormGroup.Error>
        ) : (
          name.message && <FormGroup.Help>{name.message}</FormGroup.Help>
        )}
        <FieldProblem problems={problems} field="name" />
      </FormGroup>
    </BuilderSection>
  )
}
