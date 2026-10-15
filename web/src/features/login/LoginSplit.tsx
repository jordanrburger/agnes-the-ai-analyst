import { Separator } from '@keboola/design'
import type { ReactNode } from 'react'
import { KeboolaWordmark } from './KeboolaWordmark'

export function LoginSplit({ features, children }: { features: ReactNode; children: ReactNode }) {
  return (
    <main className="login-page">
      <div className="login-split">
        <div className="login-features">
          <div className="features-content">
            {features}
            <div className="login-made-by">
              <span>Made by</span>
              <KeboolaWordmark />
            </div>
          </div>
        </div>
        <div className="login-card-wrapper">
          <div className="login-card">{children}</div>
        </div>
      </div>
    </main>
  )
}

export function Divider() {
  return <Separator label="or" className="tw:my-4" />
}

export function LoginLogo({ svg }: { svg: string }) {
  if (!svg) return null
  return (
    <div className="login-card-logo">
      <img src={`data:image/svg+xml;utf8,${encodeURIComponent(svg)}`} alt="" />
    </div>
  )
}
