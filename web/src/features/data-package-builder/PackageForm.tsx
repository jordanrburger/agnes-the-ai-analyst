import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useState } from 'react'
import { StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import type { Group, RegistryTable } from './api'
import { GroupPicker } from './GroupPicker'
import { MAX_QUESTIONS, STATUSES, questionList, withName, type PackageDraft } from './draft'
import { TablePicker, tableLabel, tableMeta } from './TablePicker'
import { pluralize } from '../../patterns/pluralize'

export interface PackageFormProps {
  draft: PackageDraft
  onChange: (draft: PackageDraft) => void
  tables: RegistryTable[]
  groups: Group[]
  editing: boolean
  pending: boolean
  onLeave?: (href: string) => void
}

function count(n: number, one: string, many: string): string {
  return pluralize(n, one, many)
}

function TextField({
  id,
  label,
  value,
  placeholder,
  help,
  maxLength,
  pending,
  onChange,
}: {
  id: string
  label: string
  value: string
  placeholder?: string
  help?: string
  maxLength?: number
  pending: boolean
  onChange: (value: string) => void
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <TextInput
        id={id}
        value={value}
        placeholder={placeholder}
        maxLength={maxLength}
        disabled={pending}
        onValueChange={onChange}
      />
      {help && <FormGroup.Help>{help}</FormGroup.Help>}
    </FormGroup>
  )
}

export function PackageForm({
  draft,
  onChange,
  tables,
  groups,
  editing,
  pending,
  onLeave,
}: PackageFormProps) {
  const [picking, setPicking] = useState(false)
  const byId = new Map(tables.map((table) => [table.id, table]))
  const groupCount = Object.keys(draft.groups).length
  const questions = questionList(draft.questions).length
  return (
    <>
      <BuilderSection number={1} title="Package" summary={draft.name || 'Not named yet'}>
        <TextField
          id="pkg-name"
          label="Name"
          value={draft.name}
          placeholder="Sales bundle"
          help="What analysts see in the Library."
          maxLength={120}
          pending={pending}
          onChange={(name) => onChange(withName(draft, name))}
        />
        <TextField
          id="pkg-slug"
          label="URL slug"
          value={draft.slug}
          placeholder="sales-bundle"
          help="Permanent — it is in this package's URL and in every grant, so it cannot change after the package is created."
          maxLength={64}
          pending={pending || editing}
          onChange={(slug) => onChange({ ...draft, slug, slugTouched: true })}
        />
        <FormGroup>
          <Label htmlFor="pkg-description">Description</Label>
          <Textarea
            id="pkg-description"
            value={draft.description}
            placeholder="What is in here, and who is it for?"
            disabled={pending}
            onChange={(event) => onChange({ ...draft, description: event.target.value })}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor="pkg-status">Status</Label>
          <Select
            id="pkg-status"
            items={STATUSES}
            value={draft.status}
            disabled={pending}
            onValueChange={(status) => status && onChange({ ...draft, status })}
          />
        </FormGroup>
        <TextField
          id="pkg-category"
          label="Category"
          value={draft.category}
          help="The eyebrow line above the card title in the Library."
          pending={pending}
          onChange={(category) => onChange({ ...draft, category })}
        />
      </BuilderSection>
      <BuilderSection
        number={2}
        title="Tables"
        summary={
          draft.tables.length ? count(draft.tables.length, 'table', 'tables') : 'No tables yet'
        }
        actions={
          <Button
            variant="secondary"
            size="small"
            disabled={pending}
            onClick={() => setPicking(true)}
          >
            Add tables
          </Button>
        }
      >
        {draft.tables.length === 0 ? (
          <StateView
            state="empty"
            message={
              tables.length === 0
                ? 'No source to draw from yet. Register tables in Tables first.'
                : 'No tables yet. Add them here, or tell the assistant what the package should carry.'
            }
          />
        ) : (
          draft.tables.map((id) => {
            const table = byId.get(id)
            return (
              <BuilderItem
                key={id}
                title={table ? tableLabel(table) : id}
                actions={
                  <Button
                    variant="invisible"
                    size="small"
                    disabled={pending}
                    aria-label={`Remove ${table ? tableLabel(table) : id}`}
                    onClick={() =>
                      onChange({ ...draft, tables: draft.tables.filter((item) => item !== id) })
                    }
                  >
                    Remove
                  </Button>
                }
              >
                <span className="tw:text-xs tw:text-muted-foreground">
                  {table ? tableMeta(table) : 'Not in the table registry any more'}
                </span>
              </BuilderItem>
            )
          })
        )}
        <TablePicker
          open={picking}
          tables={tables}
          chosen={draft.tables}
          onAdd={(ids) => onChange({ ...draft, tables: [...draft.tables, ...ids] })}
          onDismiss={() => setPicking(false)}
          onLeave={onLeave}
        />
      </BuilderSection>
      <BuilderSection
        number={3}
        title="Access"
        summary={
          groupCount
            ? `Shared with ${count(groupCount, 'group', 'groups')}`
            : 'Nobody until you add a group'
        }
      >
        <GroupPicker
          groups={groups}
          chosen={draft.groups}
          disabled={pending}
          onChange={(chosen) => onChange({ ...draft, groups: chosen })}
        />
      </BuilderSection>
      <BuilderSection
        number={4}
        title="Example questions"
        summary={questions ? count(questions, 'question', 'questions') : 'None yet'}
      >
        <FormGroup>
          <Label htmlFor="pkg-questions">Questions analysts can ask, one per line</Label>
          <Textarea
            id="pkg-questions"
            value={draft.questions}
            placeholder="Which deals closed last quarter?"
            disabled={pending}
            onChange={(event) => onChange({ ...draft, questions: event.target.value })}
          />
          <FormGroup.Help>{`Up to ${MAX_QUESTIONS}; they show on the package's page.`}</FormGroup.Help>
        </FormGroup>
      </BuilderSection>
    </>
  )
}
