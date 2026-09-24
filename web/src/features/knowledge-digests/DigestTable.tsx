import { useEffect } from 'react'
import type { DigestPreview } from './types'

/* app/web/static/js/table_scroll_cue.js binds every `.data-table-wrap` it can
   see at DOMContentLoaded, which on an SPA page is before React has rendered
   one — and the MutationObserver it then parks watches an already-bound wrap's
   own subtree, not the document, so a wrap mounted later is never adopted. The
   module anticipates exactly this and exposes `scan()` for "a page that injects
   one can say so"; without the call the pinned actions column keeps no
   `is-cue-right`, and with it no shadow — the cue that says the table continues
   underneath the frozen column. `watch()` is guarded by `data-cue-bound`, so
   calling scan again is free. */
declare global {
  interface Window {
    AgnesTableScrollCue?: { scan: () => void; update: (wrap: Element) => void }
  }
}

const MUTED = { color: 'var(--ds-text-muted)' } as const

export function matchesFilter(d: DigestPreview, filter: string): boolean {
  const q = filter.trim().toLowerCase()
  if (!q) return true
  return d.slug.toLowerCase().includes(q) || d.title.toLowerCase().includes(q)
}

export function StatusPill({ status, reason }: { status: string; reason?: string | null }) {
  const label = status ? status.charAt(0).toUpperCase() + status.slice(1) : ''
  return (
    <span className={'status-pill status-' + status} title={reason ?? undefined}>
      {label}
    </span>
  )
}

interface Props {
  digests: DigestPreview[]
  filter: string
  loading: boolean
  loadingText: string
  onEdit: (d: DigestPreview) => void
  onDelete: (d: DigestPreview) => void
}

export function DigestTable({ digests, filter, loading, loadingText, onEdit, onDelete }: Props) {
  const rows = digests.filter((d) => matchesFilter(d, filter))
  const showEmpty = !loading && digests.length === 0
  /* Once on mount: the wrap element is stable across re-renders, and the
     module's own observers take over rows arriving, leaving, or being filtered. */
  useEffect(() => {
    window.AgnesTableScrollCue?.scan()
  }, [])
  const showNoMatch = digests.length > 0 && rows.length === 0
  return (
    <div className="data-table-wrap">
      <table className="data-table data-table--pinned-actions" id="kd-table">
        <thead>
          <tr>
            <th>Title</th>
            <th>Slug</th>
            <th title="Number of source collections feeding this digest">Sources</th>
            <th>Status</th>
            <th>Generated</th>
            <th>Model</th>
            <th className="num">Actions</th>
          </tr>
        </thead>
        <tbody id="kd-tbody">
          {showNoMatch && (
            <tr>
              <td colSpan={7} className="kd-loading">
                No matches for "{filter}"
              </td>
            </tr>
          )}
          {/* The spans and the .row-actions wrapper are not decoration: the shared
              stylesheet (app/web/static/css/knowledge_digests.css) styles the cells
              through them, so a row without them renders unlike its Jinja twin. */}
          {rows.map((d) => (
            <tr key={d.id}>
              <td>
                <span className="kd-title">{d.title}</span>
              </td>
              <td>
                <span className="kd-slug">{d.slug}</span>
              </td>
              <td>
                {d.source_corpus_ids.length > 0 ? (
                  <span className="kd-sources-count">{d.source_corpus_ids.length}</span>
                ) : (
                  <span style={MUTED}>0</span>
                )}
              </td>
              <td>
                <StatusPill status={d.status} reason={d.status_reason} />
              </td>
              <td>{d.generated_at ? d.generated_at : <span style={MUTED}>never</span>}</td>
              <td>{d.model ? d.model : <span style={MUTED}>—</span>}</td>
              <td className="num">
                <div className="row-actions">
                  <button
                    className="icon-btn primary"
                    data-act="edit"
                    data-id={d.id}
                    onClick={() => onEdit(d)}
                  >
                    Edit
                  </button>
                  <button
                    className="icon-btn danger"
                    data-act="delete"
                    data-id={d.id}
                    data-title={d.title}
                    onClick={() => onDelete(d)}
                  >
                    Delete
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {loading && (
        <div id="kd-loading" className="kd-loading">
          {loadingText}
        </div>
      )}
      {showEmpty && (
        <div id="kd-empty" className="kd-empty">
          <div className="big">No maintained digests yet</div>
          <div>
            Click <strong>New digest</strong> to define your first one.
          </div>
        </div>
      )}
    </div>
  )
}
