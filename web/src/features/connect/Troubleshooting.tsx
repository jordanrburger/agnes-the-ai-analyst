import type { ReactNode } from 'react'
import { CollapsibleList, SetupCopyChip } from '../../patterns'
import { ClaudeCodeInstallGuide, RestrictedInstallGuide } from '../home/CliSetup'
import { adminRequest } from '../home/ConnectGuide'
import { AppLink } from '../../patterns/AppLink'

export type TroubleTopic = 'admin' | 'permission' | 'signin'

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
    topics.includes('admin')
      ? {
          id: 'admin',
          summary: 'Add custom connector is greyed out',
          detail: detail(
            <>
              <p className="tw:m-0">
                On a Claude Team or Enterprise plan only an owner can add connectors, and one owner
                adding {brand} covers everyone. Send your Claude admin this request.
              </p>
              <SetupCopyChip label="the request for your admin" value={adminRequest(brand, url)} />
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
              Open <strong>Customize › Connectors › {brand}</strong> and set the read-only tools to{' '}
              <strong>Always allow</strong>. Keep tools that change or delete things on{' '}
              <strong>Needs approval</strong>, so Claude checks with you first.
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
  return <TroubleList items={items} />
}

export interface TroubleItem {
  id: string
  summary: string
  detail: ReactNode
}

export function TroubleList({ items }: { items: TroubleItem[] }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">Having trouble?</h3>
      <CollapsibleList
        search={{ bounded: 'At most four help topics, fixed in code.' }}
        label="Having trouble?"
        items={items}
      />
    </div>
  )
}

export function TerminalTroubleshooting({
  brandShort,
  workspaceDir,
  cliProfileName,
  automode,
  extra,
}: {
  brandShort: string
  workspaceDir: string
  cliProfileName: string
  automode: boolean
  extra: ReactNode
}) {
  const items: TroubleItem[] = [
    {
      id: 'install',
      summary: 'I don’t have Claude Code yet',
      detail: <ClaudeCodeInstallGuide brandShort={brandShort} workspaceDir={workspaceDir} />,
    },
    {
      id: 'not-found',
      summary: '“command not found” after pasting',
      detail: detail(
        <p className="tw:m-0">
          Claude Code isn’t reachable from this terminal (on Windows the error says “is not
          recognized”). Open a new terminal, or install Claude Code first, then paste the command
          again.
        </p>,
      ),
    },
    ...(automode
      ? [
          {
            id: 'allow',
            summary: 'What the launch command allows',
            detail: detail(extra),
          },
        ]
      : []),
    {
      id: 'restricted',
      summary: 'Install by hand on a locked-down computer',
      detail: <RestrictedInstallGuide cliProfileName={cliProfileName} />,
    },
  ]
  return <TroubleList items={items} />
}
