import type { ReactNode } from 'react'

export const TextBubble = ({ children }: { children: ReactNode }) => (
  <div className="tw:w-fit tw:max-w-full tw:rounded-[var(--ds-radius-xl)] tw:bg-muted tw:px-3 tw:py-2">
    {children}
  </div>
)
