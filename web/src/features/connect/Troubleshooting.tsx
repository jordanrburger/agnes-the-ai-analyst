import { ButtonInline, Collapsible } from '@keboola/design'
import type { ReactNode } from 'react'
import { CopyValue } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { adminRequest } from '../home/ConnectGuide'

export type TroubleTopic = 'greyed' | 'permission' | 'signin'

function Topic({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Collapsible>
      <Collapsible.Trigger asChild>
        <ButtonInline>{title}</ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content>
        <div className="tw:mt-2 tw:flex tw:flex-col tw:gap-2 tw:text-sm">{children}</div>
      </Collapsible.Content>
    </Collapsible>
  )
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
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">Having trouble?</h3>
      {topics.includes('greyed') ? (
        <Topic title="“Add custom connector” is greyed out">
          <p className="tw:m-0">
            On Team and Enterprise plans only owners can add a connector. Ask your Claude admin to
            add {brand} once for everyone.
          </p>
          <CopyValue label="Copy request for your admin" value={adminRequest(brand, url)} />
        </Topic>
      ) : null}
      {topics.includes('permission') ? (
        <Topic title="Claude keeps asking for permission">
          <p className="tw:m-0">
            Open <strong>Customize › Connectors › {brand} › Tool permissions</strong> and set the
            tools to <strong>Always allow</strong>.
          </p>
        </Topic>
      ) : null}
      {topics.includes('signin') ? (
        <Topic title="Sign-in doesn't finish">
          <p className="tw:m-0">
            Close the sign-in tab and click <strong>Connect</strong> again. Still stuck?{' '}
            <AppLink href="/mcp-connect">Connect with a token instead</AppLink>.
          </p>
        </Topic>
      ) : null}
    </div>
  )
}
