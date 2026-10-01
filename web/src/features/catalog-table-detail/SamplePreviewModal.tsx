import { useEffect, useState } from 'react'

export interface SamplePreviewModalProps {
  tableId: string
  tableName: string
  open: boolean
  onClose: () => void
}

type PreviewState =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'rows'; rows: Record<string, unknown>[] }

function errorText(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string' && detail) return detail
  if (detail && typeof detail === 'object') {
    const { message, reason } = detail as { message?: unknown; reason?: unknown }
    if (typeof message === 'string' && message) return message
    if (typeof reason === 'string' && reason) return reason
  }
  return fallback
}

function PreviewTable({ rows }: { rows: Record<string, unknown>[] }) {
  if (rows.length === 0) {
    return <div className="td-preview-empty">No rows returned.</div>
  }
  const columns = Object.keys(rows[0] ?? {})
  return (
    <table className="td-preview-table">
      <thead>
        <tr>
          {columns.map((col) => (
            <th key={col}>{col}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i}>
            {columns.map((col) => (
              <td key={col}>{row[col] == null ? '' : String(row[col])}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

export function SamplePreviewModal({ tableId, tableName, open, onClose }: SamplePreviewModalProps) {
  const [state, setState] = useState<PreviewState>({ kind: 'loading' })

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setState({ kind: 'loading' })
    fetch(`/api/v2/sample/${encodeURIComponent(tableId)}?n=10`, { credentials: 'same-origin' })
      .then(async (res) => {
        if (!res.ok) {
          let message = res.statusText || `HTTP ${res.status}`
          try {
            message = errorText(await res.json(), message)
          } catch {
            void 0
          }
          if (!cancelled) setState({ kind: 'error', message })
          return
        }
        const data = await res.json()
        if (!cancelled) setState({ kind: 'rows', rows: data.rows ?? [] })
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setState({
            kind: 'error',
            message: `Network error: ${e instanceof Error ? e.message : String(e)}`,
          })
        }
      })
    return () => {
      cancelled = true
    }
  }, [open, tableId])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, onClose])

  if (!open) return null

  return (
    <div className="td-preview-modal" role="presentation">
      <div className="td-preview-backdrop" onClick={onClose} />
      <div
        className="td-preview-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="td-preview-title"
      >
        <div className="td-preview-header">
          <h3 id="td-preview-title">Sample data — {tableName}</h3>
          <button type="button" className="td-preview-close" onClick={onClose} aria-label="Close">
            ×
          </button>
        </div>
        <div className="td-preview-body">
          {state.kind === 'loading' && <div className="td-preview-loading">Loading…</div>}
          {state.kind === 'error' && <div className="td-preview-error">{state.message}</div>}
          {state.kind === 'rows' && <PreviewTable rows={state.rows} />}
        </div>
        <div className="td-preview-footer">
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  )
}
