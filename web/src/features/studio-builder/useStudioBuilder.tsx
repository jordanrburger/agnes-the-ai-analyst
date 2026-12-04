import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { Note } from '../../patterns'
import {
  BuilderSection,
  useBuilderConversation,
  type BuilderShellProps,
} from '../../patterns/BuilderShell'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { studioBuilderApi } from './api'
import { DraftField } from './DraftField'
import { LintFindings } from './LintFindings'
import {
  createdName,
  draftValues,
  filledPayload,
  isLintable,
  lintFindings,
  missingRequired,
  studioMode,
  submittedId,
  type DraftValues,
  type LintFinding,
  type StudioDomainDetail,
  type StudioMode,
} from './model'
import { useStudioAssistant } from './useStudioAssistant'
import { currentBrand } from '../../brand'

const BACK = { href: '/admin/studio', label: 'Studio' }

type Outcome = { tone: 'neutral' | 'warn'; text: string } | null

const ACTION_LABEL: Record<StudioMode, string> = {
  publish: 'Publish',
  create: 'Create',
  suggest: 'Submit for approval',
}

const draftIntro = (isAdmin: boolean) =>
  `Fill in the details — or let the assistant propose them — then ${isAdmin ? 'create directly' : 'submit for an admin to review'}.`

const REVIEW_NOTE: Record<StudioMode, string | null> = {
  publish: "Published items go through the store's automated review before they appear.",
  create: null,
  suggest: 'An admin reviews your submission before it goes live.',
}

const failureText = (error: unknown) =>
  `Failed: ${error instanceof Error ? error.message : String(error)}`

function useStudioActions(
  client: ReturnType<typeof studioBuilderApi>,
  domain: StudioDomainDetail | undefined,
  mode: StudioMode,
) {
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState<Outcome>(null)
  const [lint, setLint] = useState<LintFinding[] | null>(null)
  const [lintPassed, setLintPassed] = useState(false)
  const [done, setDone] = useState(false)

  const run = async (values: DraftValues) => {
    if (!domain || busy) return
    const missing = missingRequired(domain, values)
    if (missing.length > 0) {
      setOutcome({ tone: 'warn', text: `Fill in the required fields: ${missing.join(', ')}.` })
      return
    }
    setBusy(true)
    try {
      if (mode === 'suggest') {
        setOutcome({ tone: 'neutral', text: 'Submitting…' })
        const id = submittedId(await client.suggest(domain, filledPayload(domain, values)))
        setOutcome({ tone: 'neutral', text: `Submitted for approval: ${id}` })
        toast.success('Submitted for admin approval')
        setDone(true)
        return
      }
      if (isLintable(domain) && !lintPassed) {
        setOutcome({ tone: 'neutral', text: 'Checking…' })
        try {
          setLint(lintFindings(await client.submit(domain, values, true)))
          setOutcome({ tone: 'neutral', text: 'Reviewed — publish when ready.' })
        } catch (error) {
          setOutcome({
            tone: 'warn',
            text: `Advisory check unavailable — publish anyway. (${error instanceof Error ? error.message : String(error)})`,
          })
        } finally {
          setLintPassed(true)
        }
        return
      }
      setOutcome({ tone: 'neutral', text: 'Creating…' })
      const name = createdName(await client.submit(domain, values), values)
      setOutcome({ tone: 'neutral', text: `Created: ${name}` })
      toast.success(`Created: ${name}`)
      setDone(true)
    } catch (error) {
      setOutcome({ tone: 'warn', text: failureText(error) })
    } finally {
      setBusy(false)
    }
  }

  const edited = () => {
    setDone(false)
    setLintPassed(false)
    setLint(null)
  }

  const label = lintPassed ? 'Publish anyway' : ACTION_LABEL[mode]
  return { busy, outcome, lint, done, run, label, edited }
}

export function useStudioBuilder(
  api: ApiClient,
  slug: string,
  isAdmin: boolean,
  brand: string,
): BuilderShellProps {
  const client = useMemo(() => studioBuilderApi(api), [api])
  const query = useQuery({
    queryKey: ['studio-domain', slug],
    queryFn: () => client.domain(slug),
    retry: false,
  })
  const domain = query.data
  const title = domain?.title
  useEffect(() => {
    if (title) document.title = `${title} — ${brand} Studio`
  }, [title, brand])
  const mode = domain ? studioMode(domain, isAdmin) : 'create'
  const [edits, setValues] = useState<DraftValues>({})
  const values = useMemo(() => (domain ? draftValues(domain, edits) : edits), [domain, edits])
  const [touched, setTouched] = useState(false)
  const assistant = useStudioAssistant(client, domain?.profile)
  const actions = useStudioActions(client, domain, mode)
  const conversation = useBuilderConversation<DraftValues, null>({
    draft: values,
    send: assistant.send,
    onPatch: () => undefined,
  })
  const eyebrow = `${brand || currentBrand().full} Studio · AI-assisted`

  if (!domain) {
    const missing = query.error instanceof ApiError && query.error.status === 404
    return {
      header: { eyebrow, title: 'Studio', back: BACK },
      configLabel: 'Draft',
      config: <StateView state="loading" message="Loading builder…" />,
      conversation,
      intro: '',
      blocked: query.isError
        ? {
            message: missing ? 'This Studio builder does not exist.' : failureText(query.error),
            action: { label: 'All builders', href: BACK.href },
          }
        : undefined,
    }
  }

  const reviewNote = REVIEW_NOTE[mode]
  const edit = (key: string, value: string) => {
    setTouched(true)
    actions.edited()
    setValues((current) => ({ ...current, [key]: value }))
  }

  return {
    header: {
      eyebrow,
      title: domain.title,
      subtitle: `${domain.subtitle} The assistant grounds every suggestion in your live instance — you stay in control of what ships.`,
      back: BACK,
      primaryAction: (
        <Button disabled={actions.busy} onClick={() => void actions.run(values)}>
          {actions.label}
        </Button>
      ),
    },
    configLabel: 'Draft',
    configHint: 'editing',
    dirty: touched && !actions.done,
    config: (
      <>
        <BuilderSection number={1} title="Draft">
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{draftIntro(isAdmin)}</p>
          {domain.fields.map((spec) => (
            <DraftField
              key={spec.key}
              spec={spec}
              value={values[spec.key] ?? ''}
              onChange={(value) => edit(spec.key, value)}
            />
          ))}
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground" aria-hidden>
            Validated against your live catalog before anything ships.
          </p>
        </BuilderSection>
        <BuilderSection number={2} title={isAdmin ? 'Review' : 'Submit'}>
          {reviewNote && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{reviewNote}</p>}
          {actions.lint && (
            <>
              <p className="tw:m-0 tw:text-xs tw:font-semibold tw:text-muted-foreground">
                Advisory lint — these don’t block publishing
              </p>
              <LintFindings findings={actions.lint} />
            </>
          )}
        </BuilderSection>
        <BuilderSection number={3} title={isAdmin ? 'Publish' : 'Approval'}>
          {actions.outcome && (
            <Note tone={actions.outcome.tone} role="status">
              {actions.outcome.text}
            </Note>
          )}
        </BuilderSection>
      </>
    ),
    conversation,
    intro: `**Assistant**\n\n\`${domain.profile}\`\n\nGrounding in your instance — catalog, metrics, existing items.`,
    placeholder: 'e.g. a finance package for controlling',
    notes:
      assistant.state.kind === 'unavailable' ? (
        <Note tone="warn">{assistant.state.message}</Note>
      ) : undefined,
  }
}
