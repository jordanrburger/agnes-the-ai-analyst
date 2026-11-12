import {
  Button,
  ButtonInline,
  Checkbox,
  FormGroup,
  Label,
  TextInput,
  Textarea,
} from '@keboola/design'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import { StateView } from '../../patterns/StateView'
import {
  emptyDataset,
  emptyField,
  emptyMetric,
  type DatasetDraft,
  type FieldDraft,
  type MetricDraft,
  type ModelDraft,
} from './draft'
import { pluralize } from '../../patterns/pluralize'

export interface ModelFormProps {
  draft: ModelDraft
  onChange: (draft: ModelDraft) => void
  pending: boolean
}

function replaceAt<T>(rows: T[], index: number, row: T): T[] {
  return rows.map((current, i) => (i === index ? row : current))
}

function removeAt<T>(rows: T[], index: number): T[] {
  return rows.filter((_, i) => i !== index)
}

function count(n: number, one: string, many: string): string {
  return pluralize(n, one, many)
}

function TextField({
  id,
  label,
  value,
  placeholder,
  pending,
  onChange,
}: {
  id: string
  label: string
  value: string
  placeholder: string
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
        disabled={pending}
        onValueChange={onChange}
      />
    </FormGroup>
  )
}

function ColumnRow({
  id,
  field,
  pending,
  onChange,
  onRemove,
}: {
  id: string
  field: FieldDraft
  pending: boolean
  onChange: (field: FieldDraft) => void
  onRemove: () => void
}) {
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <TextInput
        aria-label="Column name"
        value={field.name}
        placeholder="column_name"
        disabled={pending}
        onValueChange={(name) => onChange({ ...field, name })}
      />
      <TextInput
        aria-label="Column type"
        value={field.datatype}
        placeholder="type"
        disabled={pending}
        onValueChange={(datatype) => onChange({ ...field, datatype })}
      />
      <span className="tw:flex tw:items-center tw:gap-1">
        <Checkbox
          id={`${id}-time`}
          checked={field.is_time}
          disabled={pending}
          onCheckedChange={(checked) => onChange({ ...field, is_time: checked === true })}
        />
        <Label htmlFor={`${id}-time`}>Time</Label>
      </span>
      <span className="tw:flex tw:items-center tw:gap-1">
        <Checkbox
          id={`${id}-pk`}
          checked={field.is_primary_key}
          disabled={pending}
          onCheckedChange={(checked) => onChange({ ...field, is_primary_key: checked === true })}
        />
        <Label htmlFor={`${id}-pk`}>PK</Label>
      </span>
      <Button variant="danger" size="small" disabled={pending} onClick={onRemove}>
        Remove
      </Button>
    </div>
  )
}

function DatasetRow({
  index,
  dataset,
  pending,
  onChange,
  onRemove,
}: {
  index: number
  dataset: DatasetDraft
  pending: boolean
  onChange: (dataset: DatasetDraft) => void
  onRemove: () => void
}) {
  const id = `smb-dataset-${index}`
  const fields = dataset.fields ?? []
  return (
    <BuilderItem
      title={dataset.name || `Dataset ${index + 1}`}
      actions={
        <Button variant="danger" size="small" disabled={pending} onClick={onRemove}>
          Remove dataset
        </Button>
      }
    >
      <TextField
        id={`${id}-name`}
        label="Name"
        value={dataset.name}
        placeholder="orders"
        pending={pending}
        onChange={(name) => onChange({ ...dataset, name })}
      />
      <TextField
        id={`${id}-source`}
        label="Source table"
        value={dataset.source}
        placeholder="db.public.orders"
        pending={pending}
        onChange={(source) => onChange({ ...dataset, source })}
      />
      <FormGroup>
        <Label htmlFor={`${id}-description`}>What it holds, and any caveat worth knowing</Label>
        <Textarea
          id={`${id}-description`}
          value={dataset.description}
          placeholder="Order lines. Excludes refunds."
          disabled={pending}
          onChange={(event) => onChange({ ...dataset, description: event.target.value })}
        />
      </FormGroup>
      <FormGroup>
        <Label>Columns</Label>
        {fields.length === 0 && (
          <StateView
            state="empty"
            message="No columns yet. Ask the conversation, or add one by hand."
          />
        )}
        {fields.map((field, fieldIndex) => (
          <ColumnRow
            key={fieldIndex}
            id={`${id}-field-${fieldIndex}`}
            field={field}
            pending={pending}
            onChange={(next) =>
              onChange({ ...dataset, fields: replaceAt(fields, fieldIndex, next) })
            }
            onRemove={() => onChange({ ...dataset, fields: removeAt(fields, fieldIndex) })}
          />
        ))}
        <div>
          <ButtonInline
            color="link"
            disabled={pending}
            onClick={() => onChange({ ...dataset, fields: [...fields, emptyField()] })}
          >
            + Add column
          </ButtonInline>
        </div>
      </FormGroup>
    </BuilderItem>
  )
}

function MetricRow({
  index,
  metric,
  pending,
  onChange,
  onRemove,
}: {
  index: number
  metric: MetricDraft
  pending: boolean
  onChange: (metric: MetricDraft) => void
  onRemove: () => void
}) {
  const id = `smb-metric-${index}`
  return (
    <BuilderItem
      title={metric.name || `Metric ${index + 1}`}
      actions={
        <Button variant="danger" size="small" disabled={pending} onClick={onRemove}>
          Remove metric
        </Button>
      }
    >
      <TextField
        id={`${id}-name`}
        label="Name"
        value={metric.name}
        placeholder="revenue"
        pending={pending}
        onChange={(name) => onChange({ ...metric, name })}
      />
      <TextField
        id={`${id}-expression`}
        label="Expression"
        value={metric.expression}
        placeholder="SUM(amount)"
        pending={pending}
        onChange={(expression) => onChange({ ...metric, expression })}
      />
      <TextField
        id={`${id}-dialect`}
        label="Dialect"
        value={metric.dialect}
        placeholder="ANSI_SQL"
        pending={pending}
        onChange={(dialect) => onChange({ ...metric, dialect })}
      />
      <TextField
        id={`${id}-description`}
        label="What it measures"
        value={metric.description}
        placeholder="Total order revenue, net of refunds."
        pending={pending}
        onChange={(description) => onChange({ ...metric, description })}
      />
    </BuilderItem>
  )
}

export function ModelForm({ draft, onChange, pending }: ModelFormProps) {
  const set = (patch: Partial<ModelDraft>) => onChange({ ...draft, ...patch })
  return (
    <>
      <BuilderSection number={1} title="Model" summary={draft.name || 'Not named yet'}>
        <TextField
          id="smb-name"
          label="Name"
          value={draft.name}
          placeholder="retail"
          pending={pending}
          onChange={(name) => set({ name })}
        />
        <FormGroup>
          <Label htmlFor="smb-description">Description</Label>
          <Textarea
            id="smb-description"
            value={draft.description}
            placeholder="Retail domain: orders and customers."
            disabled={pending}
            onChange={(event) => set({ description: event.target.value })}
          />
        </FormGroup>
      </BuilderSection>
      <BuilderSection
        number={2}
        title="Datasets"
        summary={count(draft.datasets.length, 'dataset', 'datasets')}
      >
        {draft.datasets.length === 0 && (
          <StateView state="empty" message="No dataset yet. A model needs at least one." />
        )}
        {draft.datasets.map((dataset, index) => (
          <DatasetRow
            key={index}
            index={index}
            dataset={dataset}
            pending={pending}
            onChange={(next) => set({ datasets: replaceAt(draft.datasets, index, next) })}
            onRemove={() => set({ datasets: removeAt(draft.datasets, index) })}
          />
        ))}
        <div>
          <Button
            variant="secondary"
            disabled={pending}
            onClick={() => set({ datasets: [...draft.datasets, emptyDataset()] })}
          >
            + Add a dataset
          </Button>
        </div>
      </BuilderSection>
      <BuilderSection
        number={3}
        title="Metrics"
        summary={
          draft.metrics.length ? count(draft.metrics.length, 'metric', 'metrics') : 'Optional'
        }
      >
        {draft.metrics.length === 0 && (
          <StateView state="empty" message="No metric yet. Datasets alone are a useful model." />
        )}
        {draft.metrics.map((metric, index) => (
          <MetricRow
            key={index}
            index={index}
            metric={metric}
            pending={pending}
            onChange={(next) => set({ metrics: replaceAt(draft.metrics, index, next) })}
            onRemove={() => set({ metrics: removeAt(draft.metrics, index) })}
          />
        ))}
        <div>
          <Button
            variant="secondary"
            disabled={pending}
            onClick={() => set({ metrics: [...draft.metrics, emptyMetric()] })}
          >
            + Add a metric
          </Button>
        </div>
      </BuilderSection>
    </>
  )
}
