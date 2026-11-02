import { Alert, Button, Checkbox, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { ConfirmAction, Note } from '../../patterns'
import type { CertifiedQueriesClient } from './api'
import {
  buildReferenceParams,
  declarationsOf,
  diffLines,
  parseExpectedResult,
  parseTolerance,
  relativeToPercent,
  type MismatchDiff,
} from './state'
import type { CertifiedQueryDetail } from './types'

export interface CertifyFormProps {
  client: CertifiedQueriesClient
  row: CertifiedQueryDetail
  onChanged: () => Promise<unknown> | void
  onDirtyChange: (dirty: boolean) => void
  toast: (message: string, kind?: 'success' | 'error') => void
}

interface Problem {
  message: string
  lines: string[]
}

interface ErrorDetail {
  code?: string
  message?: string
  diff?: MismatchDiff
}

function detailOf(error: unknown): ErrorDetail {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    return error.detail as ErrorDetail
  }
  return {}
}

function problemFor(error: unknown): Problem {
  const detail = detailOf(error)
  const status = error instanceof ApiError ? error.status : 0
  if (status === 409 && detail.code === 'definition_changed') {
    return {
      message:
        'The query changed while you were reviewing it. Your draft is kept: review the query again, then certify.',
      lines: [],
    }
  }
  if (status === 409 && detail.code === 'owner_required') {
    return {
      message: 'An admin must assign an owner before this query can be certified.',
      lines: [],
    }
  }
  if (status === 422 && detail.code === 'reference_mismatch') {
    return {
      message: 'The result of the query does not match the expected result.',
      lines: detail.diff ? diffLines(detail.diff) : [],
    }
  }
  if (status === 422 && detail.code === 'reference_execution_failed') {
    return {
      message: `The query could not be run as its owner: ${detail.message ?? 'it failed'}`,
      lines: [],
    }
  }
  return {
    message: detail.message ?? (error instanceof Error ? error.message : 'Certifying failed.'),
    lines: [],
  }
}

function initialExpected(row: CertifiedQueryDetail): string {
  return row.reference ? JSON.stringify(row.reference.expected_result, null, 2) : ''
}

function initialParams(row: CertifiedQueryDetail): Record<string, string> {
  const saved = row.reference?.params ?? {}
  return Object.fromEntries(Object.entries(saved).map(([key, value]) => [key, String(value)]))
}

function initialTolerance(row: CertifiedQueryDetail, key: 'abs' | 'rel'): string {
  const value = row.reference?.tolerance?.[key]
  if (value === undefined || value === null || Number(value) === 0) return ''
  return key === 'rel' ? relativeToPercent(Number(value)) : String(value)
}

export function CertifyForm({ client, row, onChanged, onDirtyChange, toast }: CertifyFormProps) {
  const specs = declarationsOf(row.parameters)
  const [values, setValues] = useState<Record<string, string>>(() => initialParams(row))
  const [expected, setExpected] = useState(() => initialExpected(row))
  const [abs, setAbs] = useState(() => initialTolerance(row, 'abs'))
  const [rel, setRel] = useState(() => initialTolerance(row, 'rel'))
  const [reviewedHash, setReviewedHash] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<Problem | null>(null)
  const [revokeOpen, setRevokeOpen] = useState(false)
  const [reason, setReason] = useState('')
  const [revoking, setRevoking] = useState(false)

  const dirty =
    expected !== initialExpected(row) ||
    abs !== initialTolerance(row, 'abs') ||
    rel !== initialTolerance(row, 'rel') ||
    JSON.stringify(values) !== JSON.stringify(initialParams(row))
  useEffect(() => {
    onDirtyChange(dirty)
  }, [dirty, onDirtyChange])
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])

  useEffect(() => {
    if (reviewedHash !== null && reviewedHash !== row.definition_hash) setReviewedHash(null)
  }, [row.definition_hash, reviewedHash])

  const hasOwner = row.owner != null
  const reviewed = reviewedHash === row.definition_hash
  const hasCertification = row.certification.certification_id != null

  const edit = <T,>(setter: (value: T) => void) => {
    return (value: T) => {
      setter(value)
      setProblem(null)
    }
  }

  const certify = async () => {
    const referenceParams = buildReferenceParams(specs, values)
    if (!referenceParams.ok) {
      setProblem({ message: referenceParams.error, lines: [] })
      return
    }
    const expectedResult = parseExpectedResult(expected)
    if (!expectedResult.ok) {
      setProblem({ message: expectedResult.error, lines: [] })
      return
    }
    const tolerance = parseTolerance(abs, rel)
    if (!tolerance.ok) {
      setProblem({ message: tolerance.error, lines: [] })
      return
    }
    setBusy(true)
    setProblem(null)
    try {
      await client.certify(row.id, {
        referenceParams: referenceParams.value,
        expectedResult: expectedResult.value,
        tolerance: tolerance.value,
        expectedDefinitionHash: reviewedHash ?? row.definition_hash,
      })
      setReviewedHash(null)
      toast('Query certified.', 'success')
      await onChanged()
    } catch (error) {
      setReviewedHash(null)
      setProblem(problemFor(error))
      if (error instanceof ApiError && error.status === 409) await onChanged()
    } finally {
      setBusy(false)
    }
  }

  const revoke = async () => {
    setRevoking(true)
    try {
      await client.revoke(row.id, reason.trim())
      setRevokeOpen(false)
      setReason('')
      toast('Certification revoked.', 'success')
      await onChanged()
    } catch (error) {
      setRevokeOpen(false)
      setProblem(problemFor(error))
    } finally {
      setRevoking(false)
    }
  }

  return (
    <section className="tw:flex tw:flex-col tw:gap-3" aria-label="Certify">
      <h3>{hasCertification ? 'Certify again' : 'Certify'}</h3>
      {!hasOwner && (
        <Note tone="warn">
          This query has no owner. An admin must assign an owner before it can be certified.
        </Note>
      )}
      {problem && (
        <Alert variant="error">
          <p>{problem.message}</p>
          {problem.lines.length > 0 && (
            <pre className="tw:m-0 tw:whitespace-pre-wrap tw:font-mono tw:text-xs">
              {problem.lines.join('\n')}
            </pre>
          )}
        </Alert>
      )}
      {specs.map((spec) => (
        <FormGroup key={spec.name}>
          <Label htmlFor={`cq-param-${spec.name}`}>{`Reference value of ${spec.name}`}</Label>
          <TextInput
            id={`cq-param-${spec.name}`}
            value={values[spec.name] ?? ''}
            disabled={busy}
            onValueChange={edit((value: string) =>
              setValues((prev) => ({ ...prev, [spec.name]: value })),
            )}
          />
          <FormGroup.Help>
            {`${
              spec.type === 'bool'
                ? 'true or false'
                : spec.type === 'date'
                  ? 'A date, for example 2026-01-31'
                  : `A ${spec.type} value`
            }. The query is run with this value to produce the result below.`}
          </FormGroup.Help>
        </FormGroup>
      ))}
      <FormGroup>
        <Label htmlFor="cq-expected">Expected result (JSON)</Label>
        <Textarea
          id="cq-expected"
          value={expected}
          disabled={busy}
          minRows={6}
          maxRows={16}
          placeholder='{"columns": ["revenue"], "rows": [[1250]]}'
          onValueChange={edit(setExpected)}
        />
        <FormGroup.Help>
          Advanced input. The result you have checked against a trusted source, such as a finance
          report or the source system. Write it as columns plus rows, with one value per column in
          every row. Run the query yourself first if you need to see what it returns today, and do
          not copy its output without checking it.
        </FormGroup.Help>
      </FormGroup>
      <div className="tw:grid tw:grid-cols-1 tw:gap-3 tw:md:grid-cols-2">
        <FormGroup>
          <Label htmlFor="cq-tol-abs">Allowed difference (same unit as the value)</Label>
          <TextInput
            id="cq-tol-abs"
            value={abs}
            disabled={busy}
            placeholder="0"
            onValueChange={edit(setAbs)}
          />
          <FormGroup.Help>
            For example 0.5 accepts a result within 0.5 of the expected value. Leave empty for an
            exact match.
          </FormGroup.Help>
        </FormGroup>
        <FormGroup>
          <Label htmlFor="cq-tol-rel">Allowed difference (%)</Label>
          <TextInput
            id="cq-tol-rel"
            value={rel}
            disabled={busy}
            placeholder="0"
            onValueChange={edit(setRel)}
          />
          <FormGroup.Help>
            For example 1 accepts a result within 1% of the expected value. When both are filled,
            the larger allowance applies. Leave empty for an exact match.
          </FormGroup.Help>
        </FormGroup>
      </div>
      <Note tone="neutral">
        Certifying runs the query as its owner with the reference values and compares the result. It
        certifies that the query reproduces this result, not the quality of the data.
      </Note>
      <div className="tw:flex tw:items-center tw:gap-2">
        <Checkbox
          id="cq-ack"
          checked={reviewed}
          disabled={busy}
          onCheckedChange={(checked) =>
            setReviewedHash(checked === true ? row.definition_hash : null)
          }
        />
        <label htmlFor="cq-ack">I reviewed the SQL and the parameters of this query</label>
      </div>
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          disabled={busy}
          disabledReason={
            !hasOwner
              ? 'Assign an owner first.'
              : !reviewed
                ? 'Confirm you reviewed the SQL and the parameters.'
                : expected.trim() === ''
                  ? 'Describe the expected result.'
                  : undefined
          }
          isLoading={busy}
          onClick={() => void certify()}
        >
          Certify
        </Button>
        {hasCertification && (
          <Button
            type="button"
            variant="danger"
            disabled={busy}
            onClick={() => setRevokeOpen(true)}
          >
            Revoke certification
          </Button>
        )}
      </div>
      <ConfirmAction
        open={revokeOpen}
        title="Revoke certification"
        body="This revokes every active certification of this query. Its results stop being certified."
        confirmLabel="Revoke"
        busyLabel="Revoking…"
        busy={revoking}
        confirmDisabled={reason.trim() === ''}
        onCancel={() => setRevokeOpen(false)}
        onConfirm={() => void revoke()}
      >
        <FormGroup>
          <Label htmlFor="cq-revoke-reason">Reason</Label>
          <TextInput
            id="cq-revoke-reason"
            value={reason}
            maxLength={500}
            onValueChange={setReason}
          />
        </FormGroup>
      </ConfirmAction>
    </section>
  )
}
