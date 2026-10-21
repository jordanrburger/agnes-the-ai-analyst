import { useQuery } from '@tanstack/react-query'
import {
  AppLink,
  FactList,
  SidePanelSection,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { sourcePipeline } from './model'
import type { DataSource, SourceConnection } from './types'

const count = (n: number | undefined) => String(n ?? 0)

function tableFacts(s: DataSource): Fact[] {
  const t = s.tables
  return [
    { label: 'Registered', value: count(t?.count) },
    { label: 'Distributable', value: count(t?.distributable) },
    {
      label: 'Not in a package',
      value: count(t?.unpackaged),
      tone: t?.unpackaged ? 'warn' : undefined,
    },
    { label: 'Unlinked', value: count(t?.unlinked) },
  ]
}

function feedFacts(s: DataSource): Fact[] {
  const f = s.feeds
  return [
    { label: 'Packages', value: count(f?.packages) },
    { label: 'Groups', value: count(f?.groups) },
    { label: 'People', value: f?.people === -1 ? 'Everyone' : count(f?.people) },
  ]
}

function connectionFacts(c: SourceConnection): Fact[] {
  return [
    {
      label: 'Credential',
      value: c.has_secret ? 'Stored in the vault' : 'From the environment or the connector default',
    },
    { label: 'Default connection', value: c.is_default ? 'Yes' : 'No' },
    { label: 'Chat tools', value: c.has_chat_tools ? 'On' : 'Off' },
    { label: 'Created', value: <Timestamp value={c.created_at ?? null} /> },
    ...(c.created_by ? [{ label: 'Created by', value: c.created_by }] : []),
  ]
}

export function SourceDetail({
  source,
  loadConnection,
}: {
  source: DataSource
  loadConnection: (id: string) => Promise<SourceConnection>
}) {
  const connection = useQuery({
    queryKey: ['admin-source-connection', source.id],
    queryFn: () => loadConnection(source.id),
  })
  const next = source.feeds?.next
  const pipeline = sourcePipeline(source).map((f) => ({
    label: f.label,
    value: f.value,
    title: typeof f.hint === 'string' ? f.hint : undefined,
  }))
  return (
    <>
      {next && (
        <SidePanelSection title="Next step" description={next.text}>
          <AppLink href={next.href}>{next.cta}</AppLink>
        </SidePanelSection>
      )}
      {source.source_type === 'sharepoint' && !source.derived && (
        <SidePanelSection
          title="Folders and sharing"
          description="Choose which sites, libraries and folders are indexed, and who sees each collection."
        >
          <AppLink
            href={`/admin/data-sources?source=${encodeURIComponent(source.id)}&sharepoint=${encodeURIComponent(source.id)}&sp=scope`}
          >
            Add folders
          </AppLink>
          <AppLink
            href={`/admin/data-sources?source=${encodeURIComponent(source.id)}&sharepoint=${encodeURIComponent(source.id)}&sp=share`}
          >
            Edit sharing
          </AppLink>
        </SidePanelSection>
      )}
      <SidePanelSection title="Pipeline">
        <FactList facts={pipeline} layout="properties" label="Pipeline" />
      </SidePanelSection>
      {source.tables && (
        <SidePanelSection title="Tables">
          <FactList facts={tableFacts(source)} layout="properties" label="Tables" />
        </SidePanelSection>
      )}
      {source.feeds && (
        <SidePanelSection title="Who it reaches">
          <FactList facts={feedFacts(source)} layout="properties" label="Who it reaches" />
        </SidePanelSection>
      )}
      <SidePanelSection title="Connection">
        {connection.data ? (
          <FactList
            facts={connectionFacts(connection.data)}
            layout="properties"
            label="Connection"
          />
        ) : (
          <StateView
            state={connection.isError ? 'failed' : 'loading'}
            message={
              connection.isError
                ? `Failed to load the connection: ${connection.error.message}`
                : 'Loading the connection…'
            }
          />
        )}
      </SidePanelSection>
    </>
  )
}
