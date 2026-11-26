import { ButtonInline, Checkbox } from '@keboola/design'
import { FactList, Note, StateView, type Fact } from '../../patterns'
import type { FormField, FormPageSection } from '../../patterns/FormPage'
import { formatNumber, formatUsd } from '../../patterns/numberFormat'
import { toast } from '../../patterns/toast'
import { documentSample, storedDryRun, type CostEstimate, type DryRun } from './api'
import type { StepDeps } from './deps'
import { StepButton } from './StepButton'
import { errorDetail } from './status'

export function costText(cost: CostEstimate): string {
  return cost.estimated_cost_usd === null || cost.estimated_cost_usd === undefined
    ? 'No estimate: there is no cost history from the last 30 days to base it on.'
    : `About ${formatUsd(cost.estimated_cost_usd)}, based on the average cost per document on this instance over the last 30 days.`
}

function extractedFacts(result: DryRun): Fact[] {
  const quoted = (quote?: string | null) => (quote ? `“${quote}”` : '—')
  return [
    ...result.facts.map((fact, index) => ({
      key: `fact-${index}`,
      label: fact.type,
      value: quoted(fact.quote),
    })),
    ...result.edges.map((edge, index) => ({
      key: `edge-${index}`,
      label:
        edge.src_type || edge.dst_type
          ? `${edge.type} (${edge.src_type ?? '?'} → ${edge.dst_type ?? '?'})`
          : edge.type,
      value: quoted(edge.quote),
    })),
  ]
}

function notCaptured(result: DryRun): Fact[] {
  return result.not_captured.map((item, index) => ({
    key: `missed-${index}`,
    label: item.reason || 'Not captured',
    value: item.sentence,
    tone: 'warn' as const,
  }))
}

function Checklist({ deps }: { deps: StepDeps }) {
  const questions = deps.draft.questions ?? []
  const result = storedDryRun(deps.draft)
  if (!questions.length) {
    return (
      <StateView
        state="empty"
        message="No saved question to check against."
        action={
          <ButtonInline onClick={() => deps.goTo('goal')}>Add questions in step 1</ButtonInline>
        }
      />
    )
  }
  const tick = async (question: string, on: boolean) => {
    try {
      await deps.write((draft) => {
        const current = storedDryRun(draft)
        if (!current) return {}
        const others = current.answered.filter((item) => item !== question)
        return { dry_run_results: { ...current, answered: on ? [...others, question] : others } }
      })
    } catch (error) {
      toast(errorDetail(error, 'Could not save the tick'), 'error')
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-3">
      {!result && (
        <Note tone="neutral">Run a dry run first; then tick what its result answers.</Note>
      )}
      {questions.map((question) => (
        <Checkbox
          key={question}
          disabled={!result}
          checked={result?.answered.includes(question) ?? false}
          onCheckedChange={(on) => void tick(question, on === true)}
          description="Does the result answer this?"
        >
          {question}
        </Checkbox>
      ))}
    </div>
  )
}

function PriceEstimate({ deps }: { deps: StepDeps }) {
  const { data, failed, retry } = deps.impact
  if (failed)
    return (
      <StateView
        state="failed"
        message="Could not load the price estimate."
        action={<StepButton kind="secondary" label="Try again" onClick={retry} />}
      />
    )
  if (!data) return <StateView state="loading" message="Estimating the price…" />
  return (
    <FactList
      layout="properties"
      wrapLabels
      facts={[
        {
          label: 'Documents in the sampled collections',
          value: formatNumber(data.in_scope.documents),
        },
        { label: 'Reading each of them once', value: costText(data.in_scope) },
      ]}
    />
  )
}

export function testSections(deps: StepDeps): FormPageSection[] {
  const { client, draft } = deps
  const sample = documentSample(draft)
  const result = storedDryRun(draft)
  const fields: FormField[] = [
    {
      kind: 'select',
      name: 'document',
      label: 'Document',
      options: [
        { value: '', label: 'Pick a document from the sample' },
        ...sample.map((entry, index) => ({ value: String(index), label: entry.name })),
      ],
    },
  ]
  if (result) {
    const facts = extractedFacts(result)
    const missed = notCaptured(result)
    fields.push(
      { kind: 'readonly', name: 'ran-on', label: 'Last dry run', value: result.name },
      {
        kind: 'readonly',
        name: 'facts',
        label: 'Facts & edges',
        value: facts.length ? (
          <FactList facts={facts} layout="properties" wrapLabels />
        ) : (
          'Nothing extracted.'
        ),
      },
      {
        kind: 'readonly',
        name: 'not-captured',
        label: 'Not captured',
        value: missed.length ? (
          <FactList facts={missed} layout="properties" wrapLabels />
        ) : (
          'Everything the model saw had a home in the ontology.'
        ),
      },
    )
  }
  return [
    {
      id: 'test-run',
      title: '5. Test: try the types on one document',
      description:
        'A dry run shows what would be extracted and, more usefully, what had no home. It is one paid model call on one document and writes nothing to the graph.',
      fields,
      values: { document: '' },
      submitLabel: 'Run dry run',
      onSubmit: async (values) => {
        const entry = sample[Number(values.document)]
        if (values.document === '' || !entry) {
          throw new Error('Pick a document from the sample first.')
        }
        try {
          const run = await client.dryRun(draft, entry)
          await deps.write(() => ({
            dry_run_results: { ...entry, ...run, answered: [] },
          }))
        } catch (error) {
          throw new Error(errorDetail(error, 'Dry run failed'), { cause: error })
        }
      },
    },
    {
      id: 'test-questions',
      title: 'Your questions',
      description: 'You are the judge; ticking costs nothing and makes no model call.',
      body: () => <Checklist deps={deps} />,
    },
    {
      id: 'test-price',
      title: 'Price estimate',
      description:
        'What reading documents against this ontology costs, so the price is known before you publish.',
      body: () => <PriceEstimate deps={deps} />,
    },
  ]
}
