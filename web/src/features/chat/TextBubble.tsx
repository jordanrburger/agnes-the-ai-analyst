import type { ReactNode } from 'react'

export const TextBubble = ({ children }: { children: ReactNode }) => (
  <div className="tw:min-w-0 tw:max-w-full">{children}</div>
)
