import type { ReactNode } from 'react'
import { CollapsibleList } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'

export type TroubleTopic = 'permission' | 'signin'

function detail(children: ReactNode) {
  return <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">{children}</div>
}

export function Troubleshooting({ brand, topics }: { brand: string; topics: TroubleTopic[] }) {
  const items = [
    topics.includes('permission')
      ? {
          id: 'permission',
          summary: 'Claude keeps asking for permission',
          detail: detail(
            <p className="tw:m-0">
              Open <strong>Customize › Connectors › {brand} › Tool permissions</strong> and set the
              tools to <strong>Always allow</strong>.
            </p>,
          ),
        }
      : null,
    topics.includes('signin')
      ? {
          id: 'signin',
          summary: 'Sign-in doesn’t finish',
          detail: detail(
            <p className="tw:m-0">
              Close the sign-in tab and click <strong>Connect</strong> again. Still stuck?{' '}
              <AppLink href="/mcp-connect">Connect with a token instead</AppLink>.
            </p>,
          ),
        }
      : null,
  ].filter((item) => item !== null)
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">Having trouble?</h3>
      <CollapsibleList label="Having trouble?" items={items} />
    </div>
  )
}
