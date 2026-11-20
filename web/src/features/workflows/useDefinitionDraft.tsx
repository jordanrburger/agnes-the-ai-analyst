import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Note, pluralize } from '../../patterns'
import { ApiError } from '../../api/errors'
import type { FormField, FormValues } from '../../patterns/FormPage'
import type { WorkflowsApi } from './api'
import { definitionProblems, issueText } from './definitionCheck'

const CHECK_DELAY_MS = 600
const NONE: readonly string[] = []

interface Checked {
  problems: string[]
  warnings: string[]
  unreadable: string | null
}

function unreadableText(error: unknown, problems: readonly string[]): string | null {
  if (!(error instanceof ApiError) || error.status !== 400) return null
  const detail = error.detail as { error?: unknown } | null | undefined
  return detail?.error === 'invalid_content' ? (problems[0] ?? null) : null
}

type CodeFormField = Extract<FormField, { kind: 'code' }>

export interface DefinitionDraft {
  text: string
  field: CodeFormField
  onValuesChange: (values: FormValues) => void
  problemCount: number
  unreadable: string | null
  warnings: ReactNode
  blockedReason: string | null
  showSaveFailure: (error: unknown, sent: string) => boolean
}

export function useDefinitionDraft({
  client,
  initial,
  instance,
  label,
  compareTo,
  compareLabel,
  inputLocked,
}: {
  client: WorkflowsApi
  initial: string
  instance: boolean
  label: string
  compareTo?: string
  compareLabel?: string
  inputLocked?: boolean
}): DefinitionDraft {
  const [text, setText] = useState(initial)
  const [checkedText, setCheckedText] = useState(initial)
  const [failure, setFailure] = useState<{ text: string; problems: string[] } | null>(null)
  useEffect(() => {
    if (text === checkedText) return
    const timer = window.setTimeout(() => setCheckedText(text), CHECK_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [text, checkedText])
  const blank = checkedText.trim() === ''
  const check = useQuery({
    queryKey: ['workflows', 'check', instance, checkedText],
    queryFn: async (): Promise<Checked> => {
      try {
        const result = await client.validate(checkedText, instance)
        return {
          problems: result.errors.map((issue) => issueText(checkedText, issue)),
          warnings: result.warnings.map((issue) => issueText(checkedText, issue)),
          unreadable: null,
        }
      } catch (error) {
        const problems = definitionProblems(error, checkedText)
        if (problems) return { problems, warnings: [], unreadable: unreadableText(error, problems) }
        throw error
      }
    },
    enabled: !blank,
    retry: false,
    staleTime: 30_000,
  })
  const current = text === checkedText
  const failed = failure !== null && failure.text === text ? failure.problems : null
  const checked = current && check.data ? check.data : null
  const problems = useMemo<readonly string[]>(
    () => failed ?? (checked && checked.problems.length > 0 ? checked.problems : NONE),
    [failed, checked],
  )
  const onValuesChange = useCallback((values: FormValues) => {
    setText(typeof values.yaml === 'string' ? values.yaml : '')
  }, [])
  const showSaveFailure = useCallback((error: unknown, sent: string) => {
    const found = definitionProblems(error, sent)
    if (!found) return false
    setFailure({ text: sent, problems: found })
    return true
  }, [])

  let help: ReactNode
  if (text.trim() === '') help = 'Write the definition in YAML.'
  else if (problems.length > 0)
    help = `${pluralize(problems.length, 'problem')} to fix before saving:`
  else if (!current || check.isFetching) help = 'Checking the definition…'
  else if (check.isError)
    help = 'It could not be checked as you type. It is checked again when you save.'
  else if (checked) help = 'No problems found.'
  const shownWarnings = problems.length === 0 && checked ? checked.warnings : []
  const warnings =
    shownWarnings.length > 0 ? (
      <Note
        role="status"
        heading={`${pluralize(shownWarnings.length, 'warning')}; you can still save`}
        items={shownWarnings.map((warning) => ({
          id: warning,
          tone: 'neutral' as const,
          title: warning,
        }))}
      />
    ) : null

  const field: CodeFormField = {
    kind: 'code',
    name: 'yaml',
    label,
    required: true,
    mode: 'text/plain',
    help,
    problems,
    compareTo,
    compareLabel,
    inputLocked,
  }
  const blockedReason =
    text.trim() === ''
      ? 'Write the definition first.'
      : problems.length > 0
        ? `Fix the ${pluralize(problems.length, 'problem')} shown under the definition first.`
        : null
  return {
    text,
    field,
    onValuesChange,
    problemCount: problems.length,
    unreadable: checked?.unreadable ?? null,
    warnings,
    blockedReason,
    showSaveFailure,
  }
}
