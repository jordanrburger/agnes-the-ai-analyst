import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import {
  certificationApi,
  type CertificationPrefill,
  type PrefillHints,
} from '../../features/metrics/certificationApi'
import { METRICS_PATH } from '../../features/metrics/url'
import { Note } from '../../patterns'
import { FormPage, type FormSection, type FormValues } from '../../patterns/FormPage'

interface RequestSearch {
  artifact?: string
  version?: number
  query?: string
  result?: string
}

function text(raw: unknown): string | undefined {
  return typeof raw === 'string' && raw !== '' ? raw : undefined
}

function validateSearch(raw: Record<string, unknown>): RequestSearch {
  const version = Number(raw.version)
  return {
    ...(text(raw.artifact) && { artifact: text(raw.artifact) }),
    ...(Number.isInteger(version) && version > 0 && { version }),
    ...(text(raw.query) && { query: text(raw.query) }),
    ...(text(raw.result) && { result: text(raw.result) }),
  }
}

export const Route = createFileRoute('/metric-catalog/requests_/new')({
  validateSearch,
  component: ReportRequestRoute,
})

const NO_ARTIFACT: CertificationPrefill = {
  artifact_id: '',
  artifact_title: '',
  version_number: null,
  query_name: null,
  result_id: null,
  target: null,
}

function ReportRequestRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const client = useMemo(() => certificationApi(api), [api])
  const { toasts, toast } = useToasts()
  const [baseline, setBaseline] = useState<FormValues | null>(null)
  const page = useQuery({
    queryKey: ['certification-requests', 'prefill', search],
    queryFn: async () => {
      if (!search.artifact) return NO_ARTIFACT
      const hints: PrefillHints = {
        artifact: search.artifact,
        version: search.version,
        query: search.query,
        result: search.result,
      }
      return client.prefill(hints)
    },
    retry: false,
  })

  const section = (data: CertificationPrefill): FormSection => {
    const target = data.target
    const options = [
      { value: '', label: 'Choose what should be certified' },
      ...(target
        ? [
            {
              value: 'target',
              label:
                target.kind === 'metric'
                  ? `The metric behind this number: ${target.label}`
                  : `The certified query behind this number: ${target.label}`,
            },
          ]
        : []),
      { value: 'metric', label: 'Another existing metric' },
      { value: 'certified_query', label: 'Another certified query' },
      { value: 'new_metric', label: 'A metric that does not exist yet' },
    ]
    return {
      id: 'request',
      title: 'What should be certified?',
      fields: [
        ...(data.artifact_id
          ? [
              {
                kind: 'readonly' as const,
                name: 'report',
                label: 'Reported from',
                value: [
                  data.artifact_title,
                  data.query_name ? `number ${data.query_name}` : '',
                  data.version_number ? `version ${data.version_number}` : '',
                ]
                  .filter(Boolean)
                  .join(' · '),
              },
            ]
          : []),
        {
          kind: 'select',
          name: 'source',
          label: 'The number should come from',
          required: true,
          options,
        },
        {
          kind: 'text',
          name: 'reference',
          label: 'Metric id or certified query id',
          required: true,
          maxLength: 256,
          visibleWhen: (values) =>
            values.source === 'metric' || values.source === 'certified_query',
          help: 'Pick the one you want certified. The request goes to the people who certify numbers.',
        },
        {
          kind: 'multiline',
          name: 'description',
          label: 'What the metric should measure',
          required: true,
          maxLength: 2000,
          visibleWhen: (values) => values.source === 'new_metric',
        },
        {
          kind: 'multiline',
          name: 'question',
          label: 'What needs a certified answer',
          required: true,
          maxLength: 2000,
        },
        {
          kind: 'text',
          name: 'expected',
          label: 'The value you expect (optional)',
          maxLength: 500,
        },
      ],
      values: baseline ?? {
        source: '',
        reference: '',
        description: '',
        question: data.query_name ? `Please certify the number ${data.query_name}.` : '',
        expected: '',
      },
      submitLabel: 'Send request',
      onSubmit: async (values) => {
        const source = String(values.source ?? '')
        if (!source) throw new Error('Choose what should be certified.')
        const reference =
          source === 'target' && target ? target.id : String(values.reference ?? '').trim()
        const kind = source === 'target' && target ? target.kind : source
        const description = String(values.description ?? '').trim()
        const probe = kind === 'new_metric' ? description : reference
        const known = probe ? await client.suggestions(probe.slice(0, 200)) : null
        const duplicate = known?.requests.some((request) =>
          kind === 'metric'
            ? request.metric_id === reference
            : kind === 'certified_query'
              ? request.certified_query_id === reference
              : false,
        )
        const filed = await client.file({
          question: String(values.question).trim(),
          metricId: kind === 'metric' ? reference : undefined,
          certifiedQueryId: kind === 'certified_query' ? reference : undefined,
          description: kind === 'new_metric' ? description : undefined,
          expected: String(values.expected ?? '').trim(),
          occurrence: data.artifact_id
            ? {
                artifactId: data.artifact_id,
                versionNumber: data.version_number,
                queryName: data.query_name,
                resultId: data.result_id,
              }
            : undefined,
        })
        setBaseline(values)
        toast(
          filed.outcome === 'created' && !duplicate
            ? 'Certification requested.'
            : 'This was already requested. Your vote was added and this report was recorded.',
          'success',
        )
      },
    }
  }

  return (
    <>
      <FormPage
        query={page}
        header={() => ({
          eyebrow: 'Semantic layer',
          title: 'Request certification',
          subtitle: 'Ask for a number in a report to come from something that is certified.',
          back: { href: METRICS_PATH, label: 'Metrics' },
        })}
        notes={() =>
          search.artifact ? null : (
            <Note tone="neutral">
              Open this form from a report&rsquo;s numbers page to record where the number was seen.
            </Note>
          )
        }
        sections={(data) => [section(data)]}
        loading="Loading"
        failed="This report is not available to you, so a certification cannot be requested from it."
      />
      <ToastStack toasts={toasts} />
    </>
  )
}
