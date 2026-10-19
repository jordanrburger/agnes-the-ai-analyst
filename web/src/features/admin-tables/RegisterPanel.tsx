import { Label, TextInput } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ChoiceList, Note, PanelSteps, StateView } from '../../patterns'
import { TreePicker, type TreeNode, type TreePick } from '../../patterns/TreePicker'
import type { adminTablesApi } from './api'

type Client = ReturnType<typeof adminTablesApi>

export interface PickedTable {
  key: string
  bucket: string
  table: string
  path: string
}

export interface RegisterForm {
  connectionId: string
  tables: PickedTable[]
  folder: string
  description: string
}

export interface RegisterPanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  client: Client
  busy: boolean
  onSubmit: (form: RegisterForm) => void
}

const SOURCES_KEY = ['admin-tables', 'register', 'sources'] as const

export function registryName(table: string): string {
  const name = table
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (!name) return 'table'
  return /^[0-9]/.test(name) ? `t_${name}` : name
}

function rowsText(rows: number | null | undefined): string | undefined {
  return typeof rows === 'number' ? `${rows.toLocaleString('en-US')} rows` : undefined
}

export function RegisterPanel({ open, onOpenChange, client, busy, onSubmit }: RegisterPanelProps) {
  const queryClient = useQueryClient()
  const [connectionId, setConnectionId] = useState('')
  const [picked, setPicked] = useState<Map<string, PickedTable>>(new Map())
  const [folder, setFolder] = useState('')
  const [description, setDescription] = useState('')

  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setConnectionId('')
      setPicked(new Map())
      setFolder('')
      setDescription('')
    }
  }

  const sources = useQuery({
    queryKey: SOURCES_KEY,
    queryFn: client.keboolaSources,
    enabled: open,
  })
  const connections = (sources.data ?? []).filter((s) => !s.derived)
  const chosen = connectionId || connections[0]?.id || ''

  const listing = () =>
    queryClient.fetchQuery({
      queryKey: [...SOURCES_KEY, chosen, 'tables'],
      queryFn: () => client.connectionTables(chosen),
    })

  const load = async (trail: readonly TreeNode[]): Promise<TreeNode[]> => {
    const { buckets } = await listing()
    const bucket = trail[0]
    if (!bucket)
      return buckets.map((b) => ({
        id: `bucket:${b.id}`,
        name: b.name || b.id,
        branch: true,
        selectable: false,
        meta: `${b.tables.length} tables`,
      }))
    const found = buckets.find((b) => `bucket:${b.id}` === bucket.id)
    return (found?.tables ?? []).flatMap((t) =>
      t.name ? [{ id: `${found?.id}.${t.name}`, name: t.name, meta: rowsText(t.rows) }] : [],
    )
  }

  const toggle = (pick: TreePick, on: boolean) => {
    const bucket = pick.trail[0]?.id.replace(/^bucket:/, '') ?? ''
    setPicked((current) => {
      const next = new Map(current)
      if (on)
        next.set(pick.node.id, {
          key: pick.node.id,
          bucket,
          table: pick.node.name,
          path: pick.path,
        })
      else next.delete(pick.node.id)
      return next
    })
  }

  const sourceStep = sources.isPending ? (
    <StateView state="loading" message="Loading Keboola connections…" />
  ) : sources.isError ? (
    <StateView state="failed" message="Could not load the data sources." />
  ) : connections.length === 0 ? (
    <Note tone="warn" action={{ label: 'Open data sources', href: '/admin/data-sources' }}>
      No Keboola connection is set up yet. Connect one in Data sources, then come back to register
      its tables.
    </Note>
  ) : (
    <ChoiceList
      label="Connection"
      items={connections.map((s) => ({
        value: s.id,
        title: s.name,
        description: s.subtitle ?? undefined,
      }))}
      value={chosen}
      onChange={(value) => {
        setConnectionId(value)
        setPicked(new Map())
      }}
    />
  )

  const tablesStep = (
    <TreePicker
      key={chosen}
      label="Tables to register"
      rootLabel="Buckets"
      noun={{ one: 'table', other: 'tables' }}
      load={load}
      selected={new Set(picked.keys())}
      onToggle={toggle}
    />
  )

  const tables = [...picked.values()]
  const reviewStep = (
    <>
      <p>
        {tables.length === 1
          ? `Register ${tables[0]?.path}.`
          : `Register ${tables.length} tables. Each one syncs as a full refresh and lands on the laptops of the people its data packages reach.`}
      </p>
      <Label htmlFor="register-folder">Folder (optional)</Label>
      <TextInput id="register-folder" value={folder} autoComplete="off" onValueChange={setFolder} />
      <Label htmlFor="register-description">Description (optional)</Label>
      <TextInput
        id="register-description"
        value={description}
        autoComplete="off"
        onValueChange={setDescription}
      />
    </>
  )

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title="Register tables"
      subtitle="Pick tables from a Keboola connection and start syncing them."
      label="Register steps"
      steps={[
        {
          label: 'Source',
          body: sourceStep,
          validate: () => (chosen ? null : 'Pick a Keboola connection first.'),
        },
        {
          label: 'Tables',
          body: tablesStep,
          validate: () => (picked.size > 0 ? null : 'Tick at least one table to register.'),
        },
        { label: 'Review', body: reviewStep },
      ]}
      finishLabel={tables.length === 1 ? 'Register table' : `Register ${tables.length} tables`}
      busyLabel="Registering…"
      busy={busy}
      onFinish={() =>
        onSubmit({
          connectionId: chosen,
          tables,
          folder: folder.trim(),
          description: description.trim(),
        })
      }
    />
  )
}
