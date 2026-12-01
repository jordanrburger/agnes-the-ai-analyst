import { AppLink } from '../../patterns/AppLink'
import { Button, Modal } from '@keboola/design'
import { useEffect, useState } from 'react'
import { IndexBody, StateView, type Column } from '../../patterns'
import { stateAction } from '../../patterns/IndexBody'
import { sessionFetch } from '../../api/sessionExpiry'
import { ApiError, rawDetail } from '../../api/errors'
import { isForbiddenError, loadFailureReason } from '../../api/errorMessages'
import { useDialogOpenerFocus } from '../../patterns/DialogShell'

export interface SamplePreviewModalProps {
  tableId: string
  tableName: string
  open: boolean
  onClose: () => void
}

type SampleRow = Record<string, unknown>

type PreviewState =
  | { kind: 'loading' }
  | { kind: 'error'; error: unknown; connectUrl?: string }
  | { kind: 'rows'; rows: SampleRow[] }
  | { kind: 'restricted' }

function connectLink(body: unknown): string | undefined {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (!detail || typeof detail !== 'object') return undefined
  const url = (detail as { connect_url?: unknown }).connect_url
  return typeof url === 'string' && /^https?:\/\//i.test(url) ? url : undefined
}

function isNoAccess(body: unknown): boolean {
  const scope = (body as { row_scope?: { restricted_tables?: unknown } } | null)?.row_scope
  const restricted = scope?.restricted_tables
  return (
    Array.isArray(restricted) &&
    restricted.some((entry) => (entry as { state?: unknown } | null)?.state === 'no_access')
  )
}

function sampleColumns(rows: SampleRow[]): Column<SampleRow>[] {
  return Object.keys(rows[0] ?? {}).map((name) => ({
    id: name,
    header: name,
    cell: (row) => (row[name] == null ? '' : String(row[name])),
  }))
}

function errorText(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object') {
    const { hint, message, reason, columns } = detail as {
      columns?: unknown
      hint?: unknown
      message?: unknown
      reason?: unknown
    }
    const names = Array.isArray(columns)
      ? columns.filter((c): c is string => typeof c === 'string' && c !== '')
      : []
    const suffix = names.length ? ` Protected columns: ${names.join(', ')}` : ''
    if (typeof hint === 'string' && hint) return hint + suffix
    if (typeof message === 'string' && message) return message + suffix
    if (typeof reason === 'string' && reason) return reason + suffix
  }
  return fallback
}

function reasonOf(error: unknown): string {
  const fallback = loadFailureReason(error)
  return error instanceof ApiError ? errorText(error.body, fallback) : fallback
}

function PreviewBody({ state, onRetry }: { state: PreviewState; onRetry: () => void }) {
  if (state.kind === 'loading') return <StateView state="loading" message="Loading the sample…" />
  if (state.kind === 'error') {
    const reason = reasonOf(state.error)
    if (state.connectUrl)
      return (
        <StateView
          state="blocked"
          message={
            <>
              {reason} <AppLink href={state.connectUrl}>Connect</AppLink>
            </>
          }
        />
      )
    if (isForbiddenError(state.error))
      return (
        <StateView
          state="blocked"
          message={
            state.error instanceof ApiError
              ? errorText(state.error.body, "You don't have access to the sample.")
              : "You don't have access to the sample."
          }
        />
      )
    return (
      <StateView
        state="failed"
        message={`Couldn't load the sample. ${reason}`}
        action={stateAction('failed', undefined, undefined, onRetry)}
      />
    )
  }
  if (state.kind === 'restricted') {
    return (
      <StateView
        state="empty"
        message="This table is restricted for you, so there is no sample to show. You can read its documentation, but you can't query it."
      />
    )
  }
  const rows = state.rows
  return (
    <IndexBody<SampleRow>
      columns={sampleColumns(rows)}
      rows={rows}
      rowKey={(row) => String(rows.indexOf(row))}
      state={rows.length === 0 ? 'empty' : 'ready'}
      tableClassName="ds-table"
      messages={{ loading: null, empty: 'No rows returned.' }}
    />
  )
}

export function SamplePreviewModal({ tableId, tableName, open, onClose }: SamplePreviewModalProps) {
  const [state, setState] = useState<PreviewState>({ kind: 'loading' })
  const [round, setRound] = useState(0)
  const dialogFocus = useDialogOpenerFocus()

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setState({ kind: 'loading' })
    sessionFetch(`/api/v2/sample/${encodeURIComponent(tableId)}?n=10`, {
      credentials: 'same-origin',
    })
      .then(async (res) => {
        if (!res.ok) {
          let body: unknown
          try {
            body = await res.json()
          } catch {
            void 0
          }
          const error = new ApiError(res.statusText, res.status, [], rawDetail(body), body)
          if (!cancelled) setState({ kind: 'error', error, connectUrl: connectLink(body) })
          return
        }
        const data = await res.json()
        if (!cancelled) {
          setState(
            isNoAccess(data) ? { kind: 'restricted' } : { kind: 'rows', rows: data.rows ?? [] },
          )
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setState({ kind: 'error', error: e })
        }
      })
    return () => {
      cancelled = true
    }
  }, [open, tableId, round])

  return (
    <Modal open={open} onOpenChange={(next) => !next && onClose()}>
      <Modal.Content
        size={state.kind === 'rows' && state.rows.length > 0 ? 'large' : 'medium'}
        {...dialogFocus}
      >
        <Modal.Header>Sample data — {tableName}</Modal.Header>
        <Modal.Body>
          <PreviewBody state={state} onRetry={() => setRound((n) => n + 1)} />
        </Modal.Body>
        <Modal.Footer>
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
        </Modal.Footer>
      </Modal.Content>
    </Modal>
  )
}
