import type { ReactNode } from 'react'
import { CollapsibleList, CopyValue } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { adminRequest } from '../home/ConnectGuide'

export type TroubleTopic = 'greyed' | 'permission' | 'signin'

function detail(children: ReactNode) {
  return <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">{children}</div>
}

export function Troubleshooting({
  brand,
  url,
  topics,
}: {
  brand: string
  url: string
  topics: TroubleTopic[]
}) {
  const items = [
    topics.includes('greyed')
      ? {
          id: 'greyed',
          summary: '“Add custom connector” is greyed out',
          detail: detail(
            <>
              <p className="tw:m-0">
                On Team and Enterprise plans only owners can add a connector. Ask your Claude admin
                to add {brand} once for everyone.
              </p>
              <CopyValue label="Copy request for your admin" value={adminRequest(brand, url)} />
            </>,
          ),
        }
      : null,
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
