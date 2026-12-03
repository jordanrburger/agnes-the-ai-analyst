import { Button } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { useId, useMemo, useState, type ReactNode } from 'react'
import {
  FacetChips,
  FacetFilter,
  ListSearch,
  countText,
  useFacetMenu,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { appliedCount, applyFacets } from '../../patterns/facets'
import { ConnectionRowBody, PluginRowBody, TYPE_COLOR } from './CapabilitiesSection'
import {
  KIND_LABEL,
  TYPE_LABEL,
  connectionMatches,
  connectionTag,
  holdsPlugin,
  knowledgeMatches,
  pluginMatches,
  pluginToggled,
  scopeIds,
  toggled,
  type Connection,
  type MarketplaceItem,
} from './ingredients'
import { IngredientRow, RowText, ToggleButton } from './IngredientRow'
import { KIND_COLOR } from './KnowledgeSection'
import type { KnowledgeSource } from './model'

export type PickerKind = 'knowledge' | 'capabilities'

const ADDED = 'Already added'
const FILL_ROWS = 8
const FILL_STYLE = { minHeight: '60vh' }

const kindWord = (value: string): string =>
  value === 'data' || value === 'memory' || value === 'file' ? KIND_LABEL[value] : value

function PickerShell({
  title,
  sub,
  searchId,
  fill,
  onClose,
  children,
}: {
  title: string
  sub: string
  searchId: string
  fill: boolean
  onClose: () => void
  children: ReactNode
}) {
  return (
    <DialogShell
      open
      size="large"
      title={title}
      body={sub}
      initialFocusId={searchId}
      onDismiss={onClose}
      actions={
        <Button variant="primary" onClick={onClose}>
          Done
        </Button>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3" style={fill ? FILL_STYLE : undefined}>
        {children}
      </div>
    </DialogShell>
  )
}

export interface KnowledgePickerProps {
  pool: KnowledgeSource[]
  attached: string[]
  onChange: (knowledge: string[]) => void
  onClose: () => void
}

export function KnowledgePicker({ pool, attached, onChange, onClose }: KnowledgePickerProps) {
  const searchId = useId()
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  const menu = useFacetMenu()
  const facets = useMemo(() => {
    const kinds = new Set(pool.map((source) => source.kind))
    const kind: Facet<KnowledgeSource> = {
      key: 'kind',
      label: 'Kind',
      multi: true,
      order: ['data', 'memory', 'file'],
      values: (source) => [source.kind],
      display: kindWord,
    }
    const added: Facet<KnowledgeSource> = {
      key: 'added',
      label: 'In this agent',
      options: [ADDED],
      values: (source) => (attached.includes(source.id) ? [ADDED] : []),
    }
    return kinds.size > 1 ? [kind, added] : [added]
  }, [pool, attached])
  const shown = applyFacets(
    pool.filter((source) => knowledgeMatches(source, term)),
    facets,
    selection,
  )
  return (
    <PickerShell
      title="Add data, memory or files"
      sub="Everything you can reach. Adding it here never widens what the person talking to the agent may see."
      searchId={searchId}
      fill={pool.length > FILL_ROWS}
      onClose={onClose}
    >
      {pool.length === 0 ? (
        <RowText>
          Nothing you can access yet — add data or memory from the{' '}
          <AppLink href="/catalog">Catalog</AppLink>, or upload files in{' '}
          <AppLink href="/artefacts">Files</AppLink>.
        </RowText>
      ) : (
        <>
          <div className="tw:flex tw:items-center tw:gap-2">
            <ListSearch
              id={searchId}
              count={pool.length}
              noun={{ one: 'item', other: 'items' }}
              placeholder="Search data, memory & files…"
              value={term}
              onChange={setTerm}
            />
            <FacetFilter
              label="Filter the pool"
              facets={facets}
              rows={pool}
              selection={selection}
              onChange={setSelection}
              menu={menu}
              counts
            />
          </div>
          {appliedCount(selection) > 0 && (
            <FacetChips
              facets={facets}
              selection={selection}
              onChange={setSelection}
              onEdit={(key) => menu.openAt(key)}
            />
          )}
          <RowText>{countText(shown.length, pool.length, 'item')}</RowText>
          {shown.length === 0 ? (
            <RowText>Nothing here matches that.</RowText>
          ) : (
            shown.map((source) => {
              const on = attached.includes(source.id)
              return (
                <IngredientRow
                  key={source.id}
                  onToggle={() => onChange(toggled(attached, source.id))}
                  name={source.name}
                  kind={{ label: KIND_LABEL[source.kind], color: KIND_COLOR[source.kind] }}
                  meta={source.meta ? [source.meta] : undefined}
                  action={
                    <ToggleButton
                      on={on}
                      onLabel="✓ Added"
                      offLabel="Add"
                      name={source.name}
                      onClick={() => onChange(toggled(attached, source.id))}
                    />
                  }
                >
                  {source.description && <RowText>{source.description}</RowText>}
                </IngredientRow>
              )
            })
          )}
        </>
      )}
      <RowText>
        Discover more in the <AppLink href="/catalog">Catalog</AppLink>, or upload files in{' '}
        <AppLink href="/artefacts">Files</AppLink>.
      </RowText>
    </PickerShell>
  )
}

export interface CapabilitiesPickerProps {
  plugins: MarketplaceItem[]
  connections: Connection[]
  connectionsFailed: boolean
  isAdmin: boolean
  attachedPlugins: string[]
  attachedConnections: string[]
  onPlugins: (plugins: string[]) => void
  onConnections: (connections: string[]) => void
  onClose: () => void
  pluginsOnly?: boolean
}

function ConnectionEmpty({ failed, isAdmin }: { failed: boolean; isAdmin: boolean }) {
  if (failed)
    return <RowText>Could not load connections right now — try reloading the page.</RowText>
  return isAdmin ? (
    <RowText>
      No connections yet. Register an MCP server in{' '}
      <AppLink href="/admin/mcp-sources">MCP sources</AppLink>.
    </RowText>
  ) : (
    <RowText>No connections yet. Ask an admin to register an MCP server.</RowText>
  )
}

export function CapabilitiesPicker({
  plugins,
  connections,
  connectionsFailed,
  isAdmin,
  attachedPlugins,
  attachedConnections,
  onPlugins,
  onConnections,
  onClose,
  pluginsOnly = false,
}: CapabilitiesPickerProps) {
  const searchId = useId()
  const [term, setTerm] = useState('')
  const offered = pluginsOnly ? [] : connections
  const taken = scopeIds(plugins)
  const shownPlugins = plugins.filter((item) => pluginMatches(item, term))
  const shownConnections = offered.filter((connection) => connectionMatches(connection, term))
  const total = plugins.length + offered.length
  const searching = term.trim() !== ''
  return (
    <PickerShell
      title={pluginsOnly ? 'Add a skill or plugin' : 'Add a plugin, skill or connection'}
      sub={
        pluginsOnly
          ? 'Any skill or plugin available to you, not only the ones your agents already use.'
          : 'Any plugin, skill or connected system (MCP server) available to you — not only the ones your agents already use.'
      }
      searchId={searchId}
      fill={total > FILL_ROWS}
      onClose={onClose}
    >
      <ListSearch
        id={searchId}
        count={total}
        noun={{ one: 'item', other: 'items' }}
        placeholder={
          pluginsOnly ? 'Search skills & plugins…' : 'Search plugins, skills & connections…'
        }
        value={term}
        onChange={setTerm}
      />
      <RowText>{countText(shownPlugins.length + shownConnections.length, total, 'item')}</RowText>
      {shownPlugins.map((item) => {
        const on = holdsPlugin(attachedPlugins, item, taken)
        return (
          <IngredientRow
            key={item.id}
            onToggle={() => onPlugins(pluginToggled(attachedPlugins, item, taken))}
            name={item.name}
            kind={{ label: TYPE_LABEL[item.type], color: TYPE_COLOR[item.type] }}
            meta={[
              ...(item.installed ? ['Agents can use this'] : []),
              ...(item.category ? [item.category] : []),
            ]}
            action={
              <ToggleButton
                on={on}
                onLabel="✓ Enabled"
                offLabel="+ Enable"
                name={item.name}
                onClick={() => onPlugins(pluginToggled(attachedPlugins, item, taken))}
              />
            }
          >
            <PluginRowBody item={item} />
          </IngredientRow>
        )
      })}
      {shownPlugins.length === 0 && shownConnections.length === 0 && (
        <RowText>
          {plugins.length ? (
            `No plugins or skills match “${term}”.`
          ) : (
            <>
              No plugins or skills are available to you yet — browse the{' '}
              <AppLink href="/catalog?kind=plugins">Catalog</AppLink>.
            </>
          )}
        </RowText>
      )}
      {shownConnections.map((connection) => {
        const on = attachedConnections.includes(connection.id)
        return (
          <IngredientRow
            key={connection.id}
            onToggle={() => onConnections(toggled(attachedConnections, connection.id))}
            name={connection.name}
            kind={{ label: 'Connection', color: 'blue-inverse' }}
            meta={[connectionTag(connection)]}
            action={
              <ToggleButton
                on={on}
                onLabel="✓ Added"
                offLabel="Add"
                name={connection.name}
                onClick={() => onConnections(toggled(attachedConnections, connection.id))}
              />
            }
          >
            <ConnectionRowBody connection={connection} />
          </IngredientRow>
        )
      })}
      {!pluginsOnly && connections.length === 0 && !searching && (
        <ConnectionEmpty failed={connectionsFailed} isAdmin={isAdmin} />
      )}
      <RowText>
        Browse the full set in the <AppLink href="/catalog?kind=plugins">Catalog</AppLink>.
      </RowText>
    </PickerShell>
  )
}
