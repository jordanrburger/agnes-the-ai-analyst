import { Button, Tooltip } from '@keboola/design'
import { AppWindow, ExternalLink } from '@keboola/design/icons'
import { AppLink } from '../../patterns/AppLink'
import { ChatCaption, ChatThingList } from '../../patterns/ChatBlocks'
import { pluralize } from '../../patterns/pluralize'
import { type AnswerDataApp, linkable, sameOriginUrl } from './dataApp'

export type OpenDataApp = (slug: string, url: string) => void

export const DataAppRows = ({
  apps,
  onOpen,
}: {
  apps: readonly AnswerDataApp[]
  onOpen: OpenDataApp | undefined
}) => {
  const origin = window.location.origin
  return (
    <ChatThingList
      label={pluralize(apps.length, 'app', 'apps')}
      caption={
        <ChatCaption
          icon={<AppWindow />}
          title={pluralize(apps.length, 'app', 'apps')}
          meta="Used in this answer"
        />
      }
      items={apps.map((app) => {
        const href = linkable(app.url, origin)
        const inPane = onOpen && app.url ? sameOriginUrl(app.url, origin) : null
        return {
          key: app.slug || 'app',
          kind: <AppWindow />,
          tone: 'app' as const,
          name: app.name,
          meta: ['Data app', app.status].filter(Boolean).join(' · '),
          snippet: app.password ? (
            <>
              Password: <code>{app.password}</code>
            </>
          ) : undefined,
          hoverActions:
            href && inPane ? (
              <Tooltip tooltip="Open in new tab" placement="top" triggerAsChild>
                <Button variant="invisible" size="icon-xs" asChild>
                  <AppLink
                    href={href}
                    external
                    externalMark={false}
                    aria-label={`Open ${app.name} in new tab`}
                  >
                    <ExternalLink aria-hidden />
                  </AppLink>
                </Button>
              </Tooltip>
            ) : undefined,
          actions:
            inPane && onOpen ? (
              <Button
                variant="secondary"
                size="small"
                aria-label={`Open ${app.name}`}
                onClick={() => onOpen(app.slug, inPane)}
              >
                <AppWindow aria-hidden size={13} />
                Open app
              </Button>
            ) : href ? (
              <Button variant="secondary" size="small" asChild>
                <AppLink
                  href={href}
                  external
                  externalMark={false}
                  aria-label={`Open ${app.name} in new tab`}
                >
                  <ExternalLink aria-hidden size={13} />
                  Open app
                </AppLink>
              </Button>
            ) : undefined,
        }
      })}
    />
  )
}
