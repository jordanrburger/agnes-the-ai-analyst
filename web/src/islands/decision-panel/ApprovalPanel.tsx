import { Button } from '@keboola/design'
import { CircleAlert, Globe, Hand, TriangleAlert } from '@keboola/design/icons'
import { useEffect, useRef } from 'react'
import type { ApprovalObject, ApprovalOpenDetail } from './events'

const FRAME_WIDTH = 1280
const FRAME_HEIGHT = 720
const PAGE_CSP =
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; font-src data:">'

function PagePreview({ html, title }: { html: string; title: string }) {
  const box = useRef<HTMLDivElement>(null)
  const frame = useRef<HTMLIFrameElement>(null)
  useEffect(() => {
    const fit = () => {
      if (!box.current || !frame.current) return
      frame.current.style.transform = `scale(${box.current.clientWidth / FRAME_WIDTH})`
    }
    fit()
    if (typeof ResizeObserver === 'undefined' || !box.current) return
    const observer = new ResizeObserver(fit)
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])
  return (
    <div ref={box} className="approval-panel__page">
      <iframe
        ref={frame}
        title={`Preview of ${title}`}
        sandbox=""
        tabIndex={-1}
        aria-hidden
        width={FRAME_WIDTH}
        height={FRAME_HEIGHT}
        srcDoc={PAGE_CSP + html}
      />
    </div>
  )
}

function ApprovalObjectView({ object, title }: { object: ApprovalObject; title: string }) {
  if (object.type === 'page') return <PagePreview html={object.html} title={title} />
  if (object.type === 'code') {
    return (
      <pre className="approval-panel__code">
        <code>{object.text}</code>
      </pre>
    )
  }
  if (object.type === 'facts') {
    return (
      <dl className="approval-panel__facts">
        {object.facts.map((f, i) => (
          <div key={i} className="approval-panel__fact">
            <dt>{f.label}</dt>
            <dd>{f.value}</dd>
          </div>
        ))}
      </dl>
    )
  }
  return (
    <div className="approval-panel__markup" dangerouslySetInnerHTML={{ __html: object.html }} />
  )
}

type Props = {
  approval: ApprovalOpenDetail
  onDecide: (decision: 'allow' | 'deny') => void
}

export function ApprovalPanel({ approval, onDecide }: Props) {
  const title = `${approval.brand} needs your OK`
  const page = approval.object?.type === 'page' ? approval.object : null
  return (
    <section
      className="question-panel approval-panel"
      aria-label={`${title}: ${approval.question}`}
    >
      <header className="question-panel__head">
        <Hand className="question-panel__icon" aria-hidden />
        <span className="question-panel__title">{title}</span>
      </header>
      <div
        className={`question-panel__body approval-panel__body${page ? ' approval-panel__body--split' : ''}`}
      >
        <div className="approval-panel__main">
          <span className="question-panel__question">{approval.question}</span>
          {approval.refusal && (
            <p className="approval-panel__line approval-panel__line--danger">
              <CircleAlert aria-hidden />
              {approval.refusal}
            </p>
          )}
          {approval.consequences.map((c, i) => (
            <p key={i} className="approval-panel__line approval-panel__line--warning">
              {/link|without signing in|anyone/i.test(c) ? (
                <Globe aria-hidden />
              ) : (
                <TriangleAlert aria-hidden />
              )}
              {c}
            </p>
          ))}
          {approval.object && !page && (
            <ApprovalObjectView object={approval.object} title={approval.question} />
          )}
          {approval.detailsHtml && (
            <details className="approval-panel__details">
              <summary>Details</summary>
              <div dangerouslySetInnerHTML={{ __html: approval.detailsHtml }} />
            </details>
          )}
        </div>
        {page && <PagePreview html={page.html} title={approval.question} />}
      </div>
      <footer className="question-panel__actions">
        <span className="question-panel__spacer" />
        <Button variant="secondary" size="small" onClick={() => onDecide('deny')}>
          {approval.denyLabel}
        </Button>
        <Button
          variant={approval.danger ? 'danger' : 'primary'}
          size="small"
          onClick={() => onDecide('allow')}
        >
          {approval.allowLabel}
        </Button>
      </footer>
    </section>
  )
}
