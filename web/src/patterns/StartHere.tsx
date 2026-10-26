import { Children, useId, type ReactNode } from 'react'
import './LandingPage.css'

export interface StartHereProps {
  title?: string
  line?: ReactNode
  lead?: ReactNode
  children: ReactNode
}

export function StartHere({ title = 'Start here', line, lead, children }: StartHereProps) {
  const id = useId()
  const count = Children.toArray(children).length
  return (
    <div className="start-here">
      {lead && <div className="start-here__lead">{lead}</div>}
      <section className="start-here__body" aria-labelledby={id}>
        <div className="start-here__head">
          <h2 id={id} className="start-here__title">
            {title}
          </h2>
          {line && <p className="start-here__line">{line}</p>}
        </div>
        <div className="start-here__grid" data-count={Math.min(count, 4)}>
          {children}
        </div>
      </section>
    </div>
  )
}
