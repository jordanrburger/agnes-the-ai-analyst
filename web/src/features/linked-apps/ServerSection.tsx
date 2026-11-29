import { AppLink } from '../../patterns/AppLink'
import { Button } from '@keboola/design'
import { ListSearch, Note, StateView, matchesAllTerms } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import type { Server } from './lister'
import { useUrlSearchTerm } from '../../patterns/listState'

const NOUN = { one: 'server', other: 'servers' }

export interface ServerSectionProps {
  servers: Server[] | undefined
  failed: boolean
  onRetry: () => void
  chosenId: string | null
  pending: boolean
  onChoose: (id: string | null) => void
}

function ConnectAnother() {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <AppLink href="/admin/mcp-sources?add=1">Connect a tool</AppLink>
      <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
        This opens the source builder, so you will leave this page. You can publish the new server's
        apps there — it carries this same panel — or come back here afterwards and pick it from the
        list.
      </p>
    </div>
  )
}

function blockedReason(server: Server) {
  if (server.listerToolId) return null
  return server.listerSwitchedOff ? 'its app lister is switched off' : 'cannot list apps'
}

export function ServerSection({
  servers,
  failed,
  onRetry,
  chosenId,
  pending,
  onChoose,
}: ServerSectionProps) {
  const { term, setTerm } = useUrlSearchTerm('servers_q', { count: servers?.length })
  const chosen = servers?.find((server) => server.id === chosenId)
  const body = () => {
    if (failed)
      return (
        <Note tone="warn" action={{ label: 'Try again', onClick: onRetry }}>
          Could not read the connected servers.
        </Note>
      )
    if (!servers) return <StateView state="loading" message="Reading the connected servers" />
    if (servers.length === 0)
      return (
        <StateView
          state="empty"
          message="No server is connected yet. Apps are cataloged from a connected tool server that can list them."
          action={<AppLink href="/admin/mcp-sources?add=1">Connect a tool</AppLink>}
        />
      )
    const visible = term.trim()
      ? servers.filter((server) => matchesAllTerms(`${server.name} ${server.url}`, term.trim()))
      : servers
    return (
      <>
        {servers.every((server) => !server.listerToolId) && (
          <Note tone="neutral">None of your connected servers can list apps.</Note>
        )}
        {(servers.length > 6 || (term !== '' && servers.length > 0)) && (
          <ListSearch count={servers.length} noun={NOUN} value={term} onChange={setTerm} />
        )}
        {visible.length === 0 ? (
          <StateView state="nothing_found" message="No server matches your search." />
        ) : (
          visible.map((server) => {
            const reason = blockedReason(server)
            const isChosen = server.id === chosenId
            return (
              <BuilderItem
                key={server.id}
                title={server.name}
                actions={
                  <Button
                    variant="secondary"
                    disabled={pending}
                    disabledReason={reason ?? undefined}
                    onClick={() => onChoose(isChosen ? null : server.id)}
                  >
                    {isChosen ? '✓ Chosen' : 'Choose'}
                  </Button>
                }
              >
                {server.url && (
                  <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{server.url}</p>
                )}
                {reason && <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{reason}</p>}
              </BuilderItem>
            )
          })
        )}
        <ConnectAnother />
      </>
    )
  }
  return (
    <BuilderSection number={1} title="Server" summary={chosen?.name ?? 'none chosen'}>
      <p className="tw:m-0">
        Connected servers that expose a tool for listing apps. One at a time — the catalog belongs
        to the server it came from.
      </p>
      {body()}
    </BuilderSection>
  )
}
