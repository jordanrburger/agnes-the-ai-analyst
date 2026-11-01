import {
  Button,
  Checkbox,
  Collapsible,
  FormGroup,
  Label,
  NumberInput,
  Select,
  Textarea,
  TextInput,
} from '@keboola/design'
import { FileText, Presentation } from '@keboola/design/icons'
import { useEffect, useId, useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { ChoiceList, Note } from '../../patterns'
import type { FormField, FormSection, FormValues } from '../../patterns/FormPage'
import type { ReaderMenuItem } from './api'
import { MENU_FIELD } from './settings'

const MENU_GROUP_TITLES: Record<string, string> = {
  Primary: 'Sharing and feedback',
  Read: 'Reading and downloads',
  AI: 'AI assistance',
  Footer: 'About this document',
}

const OPENING_CHOICES = [
  {
    value: 'off',
    title: 'Document only',
    description: 'Read as a continuous page. Presentation is not offered.',
    leading: <FileText size={24} />,
  },
  {
    value: 'available',
    title: 'Document, with presentation available',
    description: 'Open as a document. Readers can switch to a presentation from the menu.',
    leading: (
      <>
        <FileText size={20} />
        <Presentation size={20} />
      </>
    ),
  },
  {
    value: 'start',
    title: 'Presentation first',
    description: 'Open one slide at a time. Readers can return to the document.',
    leading: <Presentation size={24} />,
  },
]

const sameValues = (left: FormValues, right: FormValues) =>
  JSON.stringify(left) === JSON.stringify(right)

export function ReaderSettingsForm({
  section,
  menuItems,
  onDirtyChange,
}: {
  section: FormSection
  menuItems?: ReaderMenuItem[]
  onDirtyChange: (dirty: boolean) => void
}) {
  const prefix = useId()
  const [values, setValues] = useState(section.values)
  const [baseline, setBaseline] = useState(section.values)
  const [revision, setRevision] = useState(section.revision)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const dirty = !sameValues(values, baseline)
  if (!dirty && !busy && revision !== section.revision) {
    setRevision(section.revision)
    setValues(section.values)
    setBaseline(section.values)
  }
  useEffect(() => onDirtyChange(dirty || busy), [dirty, busy, onDirtyChange])
  const change = (name: string, value: string | boolean) =>
    setValues((current) => ({ ...current, [name]: value }))
  const computed = (node: ReactNode | ((values: FormValues) => ReactNode)) =>
    typeof node === 'function' ? node(values) : node
  const control = (field: FormField) => {
    if (field.visibleWhen && !field.visibleWhen(values)) return null
    const id = `${prefix}-${field.name}`
    const help = computed(field.help)
    const value = values[field.name]
    if (field.kind === 'toggle')
      return (
        <Checkbox
          key={field.name}
          checked={value === true}
          description={help}
          onCheckedChange={(checked) => change(field.name, checked)}
        >
          {field.label}
        </Checkbox>
      )
    if (field.kind === 'readonly')
      return (
        <FormGroup key={field.name}>
          <Label>{field.label}</Label>
          <p>{computed(field.value)}</p>
          {help && <p>{help}</p>}
        </FormGroup>
      )
    return (
      <FormGroup key={field.name}>
        <Label htmlFor={id} id={`${id}-label`}>
          {field.label}
        </Label>
        {field.name === 'presentation' && menuItems ? (
          <ChoiceList
            label="Opening view"
            items={OPENING_CHOICES}
            value={String(value)}
            onChange={(next) => change(field.name, next)}
            describe="always"
          />
        ) : field.kind === 'select' ? (
          <Select
            aria-labelledby={`${id}-label`}
            aria-describedby={help ? `${id}-help` : undefined}
            items={field.options}
            value={String(value ?? '')}
            onValueChange={(next) => change(field.name, next ?? '')}
          />
        ) : field.kind === 'multiline' ? (
          <Textarea
            id={id}
            aria-describedby={help ? `${id}-help` : undefined}
            value={String(value ?? '')}
            placeholder={field.placeholder}
            onValueChange={(next) => change(field.name, next)}
          />
        ) : field.kind === 'number' ? (
          <NumberInput
            id={id}
            aria-labelledby={`${id}-label`}
            aria-describedby={help ? `${id}-help` : undefined}
            value={value === '' || value == null ? undefined : Number(value)}
            min={field.min}
            max={field.max}
            onValueChange={(next) => change(field.name, next == null ? '' : String(next))}
          />
        ) : field.kind === 'text' ? (
          <TextInput
            id={id}
            aria-labelledby={`${id}-label`}
            aria-describedby={help ? `${id}-help` : undefined}
            type={field.type}
            value={String(value ?? '')}
            placeholder={field.placeholder}
            onValueChange={(next) => change(field.name, next)}
            onChange={(event) => change(field.name, event.currentTarget.value)}
          />
        ) : null}
        {help && <p id={`${id}-help`}>{help}</p>}
      </FormGroup>
    )
  }
  const groups = [...new Set(menuItems?.map((item) => item.group_label))]
  return (
    <form
      aria-label={section.title}
      onSubmit={(event) => {
        event.preventDefault()
        if (busy || !dirty) return
        setBusy(true)
        setError(null)
        void Promise.resolve()
          .then(() => section.onSubmit(values))
          .then(() => {
            setBaseline(values)
          })
          .catch((failure: unknown) => {
            setError(
              `${humanError(failure)} Your changes are still here. Check them and try saving again.`,
            )
          })
          .finally(() => setBusy(false))
      }}
    >
      {section.intro && <div className="form-page__intro">{section.intro}</div>}
      <fieldset disabled={busy} className="tw:border-0 tw:m-0 tw:p-0 tw:flex tw:flex-col tw:gap-4">
        {section.fields
          .filter((field) => !menuItems || !field.name.startsWith(MENU_FIELD))
          .map(control)}
        {menuItems && values.reader_menu === true && groups.length > 0 && (
          <Collapsible open={menuOpen} onOpenChange={setMenuOpen}>
            <Collapsible.Trigger asChild>
              <Button type="button" variant="inline">
                Choose reader menu actions ·{' '}
                {menuItems.filter((item) => values[`${MENU_FIELD}${item.key}`] === true).length}{' '}
                shown
              </Button>
            </Collapsible.Trigger>
            <Collapsible.Content forceMount hidden={!menuOpen}>
              <div className="tw:flex tw:flex-col tw:gap-4">
                {groups.map((group) => (
                  <fieldset
                    key={group}
                    className="tw:border-0 tw:m-0 tw:p-0 tw:flex tw:flex-col tw:gap-2"
                  >
                    <legend>{MENU_GROUP_TITLES[group] ?? group}</legend>
                    {menuItems
                      .filter((item) => item.group_label === group)
                      .map((item) => {
                        const field = section.fields.find(
                          (candidate) => candidate.name === `${MENU_FIELD}${item.key}`,
                        )
                        return field ? control({ ...field, label: item.label }) : null
                      })}
                  </fieldset>
                ))}
              </div>
            </Collapsible.Content>
          </Collapsible>
        )}
      </fieldset>
      {error && (
        <Note tone="danger" role="alert">
          {error}
        </Note>
      )}
      {dirty && <p role="status">Unsaved changes in {section.title.toLowerCase()}.</p>}
      <div className="form-page__actions">
        <Button type="submit" variant={dirty ? 'primary' : 'secondary'} disabled={!dirty || busy}>
          {busy ? 'Saving…' : section.submitLabel}
        </Button>
        <Button
          type="button"
          variant="invisible"
          disabled={!dirty || busy}
          onClick={() => {
            setValues(baseline)
            setError(null)
          }}
        >
          Cancel
        </Button>
      </div>
    </form>
  )
}
