import type { ReactNode } from 'react'

export const TextBubble = ({ children }: { children: ReactNode }) => (
  <div
    className="tw:w-fit tw:max-w-full tw:bg-muted tw:px-3 tw:py-2"
    style={{ borderRadius: 'var(--ds-radius-xl)' }}
  >
    {children}
  </div>
)
