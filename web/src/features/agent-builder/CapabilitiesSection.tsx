import { Button } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { Plus } from '@keboola/design/icons'
import { useState } from 'react'
import { ConfirmAction, LoadFailed, Note, StateView } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import { IconButton } from '../../patterns/IconButton'
import { ConnectionSignIn, WithheldList } from './ConnectionSignIn'
import {
  TYPE_LABEL,
  connectionNote,
  connectionTag,
  holdsPlugin,
  pluginIds,
  pluginToggled,
  scopeIds,
  signInModeOf,
  toggled,
  toolsHealthLine,
  toolsPreview,
  unknownConnection,
  unknownPlugin,
  withSignInMode,
  withheldFor,
  type Connection,
  type MarketplaceItem,
  type SignInMode,
} from './ingredients'
import { IngredientRow, RemoveButton, RowText } from './IngredientRow'
import type { BuilderAgent, WorkingCopy } from './model'
import { ToolsetList } from './ToolsetList'
import type { Ingredients } from './useIngredients'
import { useSectionLink } from './sectionLink'

export const TYPE_COLOR = {
  plugin: 'blue-inverse',
  skill: 'purple-inverse',
  agent: 'teal-inverse',
} as const

const TITLE = 'Capabilities'
const ADD = 'Add a plugin, skill or connection'

export interface CapabilitiesSectionProps {
  number: number
  agent: BuilderAgent
  readOnly: boolean
  mine: boolean
  saved: boolean
  pluginsNav: boolean
  ingredients: Ingredients
  onEdit: <K extends keyof WorkingCopy>(field: K, value: WorkingCopy[K]) => void
  onAdd: () => void
}

export function PluginRowBody({ item }: { item: MarketplaceItem }) {
  return item.description ? <RowText>{item.description}</RowText> : null
}

export function ConnectionRowBody({ connection }: { connection: Connection }) {
  const note = connectionNote(connection)
  return (
    <>
      <RowText>{toolsPreview(connection)}</RowText>
      {note && <RowText>{note}</RowText>}
    </>
  )
}

export function CapabilitiesSection({
  number,
  agent,
  readOnly,
  mine,
  saved,
  pluginsNav,
  ingredients,
  onEdit,
  onAdd,
}: CapabilitiesSectionProps) {
  const link = useSectionLink('capabilities')
  const [formSource, setFormSource] = useState<string | null>(null)
  const [removing, setRemoving] = useState<string | null>(null)
  const [askOwner, setAskOwner] = useState<Connection | null>(null)
  const { plugins, connections, myConnections, credentials } = ingredients
  const withheld = agent.tools_health.tools_unavailable
  const pool = plugins ?? []
  const connPool = connections ?? []
  const taken = scopeIds(pool)
  const attached = pool.filter((item) => holdsPlugin(agent.plugins, item, taken))
  const unknown = agent.plugins.filter(
    (id) => !pool.some((item) => pluginIds(item, taken).includes(id)),
  )
  const attachedConn = connPool.filter((connection) => agent.connections.includes(connection.id))
  const unknownConn = agent.connections.filter((id) => !connPool.some((entry) => entry.id === id))
  const strayWithheld = withheldFor(withheld, null)
  const health = toolsHealthLine(agent.tools_health)
  const canHoldTokens =
    mine && saved && !credentials.unavailable && credentials.rows !== null && !readOnly
  const nothing =
    attached.length === 0 &&
    unknown.length === 0 &&
    attachedConn.length === 0 &&
    unknownConn.length === 0

  const setMode = (connection: Connection, mode: SignInMode) => {
    if (mode === 'owner') {
      setAskOwner(connection)
      return
    }
    onEdit('sign_in_modes', withSignInMode(agent.sign_in_modes, connection.id, mode))
  }

  const addButton = !readOnly && (
    <Button variant="secondary" onClick={onAdd}>
      + {ADD}
    </Button>
  )

  const body = (() => {
    if (ingredients.pluginsFailed)
      return <LoadFailed what="the marketplace" query={ingredients.pluginsQuery} />
    if (nothing) {
      if (plugins === null || connections === null)
        return <StateView state="loading" message="Loading tools…" />
      return (
        <StateView
          state="empty"
          message={
            <>
              <strong>No tools yet.</strong> Tell the builder what it should be able to do and it
              picks the plugin or skill. Or add a plugin, skill or connection by hand.
            </>
          }
          action={addButton || undefined}
        />
      )
    }
    return (
      <>
        {attached.map((item) => (
          <IngredientRow
            key={item.id}
            name={item.name}
            kind={{ label: TYPE_LABEL[item.type], color: TYPE_COLOR[item.type] }}
            meta={item.category ? [item.category] : undefined}
            action={
              !readOnly && (
                <RemoveButton
                  label={item.name}
                  onClick={() => onEdit('plugins', pluginToggled(agent.plugins, item, taken))}
                />
              )
            }
          >
            <PluginRowBody item={item} />
          </IngredientRow>
        ))}
        {unknown.map((id) => {
          const row = unknownPlugin(id, plugins === null, ingredients.pluginsPartial)
          return (
            <IngredientRow
              key={id}
              name={row.name}
              state={row.state}
              action={
                !readOnly && (
                  <RemoveButton
                    label={row.name}
                    onClick={() => onEdit('plugins', toggled(agent.plugins, id))}
                  />
                )
              }
            >
              {row.description && <RowText>{row.description}</RowText>}
            </IngredientRow>
          )
        })}
        {attachedConn.map((connection) => {
          const credential = credentials.rows?.find((row) => row.ref === connection.id) ?? null
          return (
            <IngredientRow
              key={connection.id}
              name={connection.name}
              kind={{ label: 'Connection', color: 'blue-inverse' }}
              meta={[connectionTag(connection)]}
              action={
                !readOnly && (
                  <RemoveButton
                    label={connection.name}
                    onClick={() => onEdit('connections', toggled(agent.connections, connection.id))}
                  />
                )
              }
            >
              <ConnectionRowBody connection={connection} />
              {!connection.purchased && (
                <ConnectionSignIn
                  connection={connection}
                  mine={mine}
                  mode={signInModeOf(agent.sign_in_modes, connection.id)}
                  credential={mine ? credential : null}
                  canHoldToken={canHoldTokens && connection.signIn !== 'personal_oauth'}
                  pluginsNav={pluginsNav}
                  withheld={withheldFor(withheld, connection.id)}
                  readOnly={readOnly}
                  form={
                    formSource === connection.id
                      ? {
                          busy: ingredients.saveCredential.busy,
                          error: ingredients.saveCredential.error,
                          onCancel: () => {
                            setFormSource(null)
                            ingredients.saveCredential.reset()
                          },
                          onSave: (value) =>
                            void ingredients.saveCredential
                              .run({ sourceId: connection.id, value })
                              .then(() => setFormSource(null))
                              .catch(() => undefined),
                        }
                      : null
                  }
                  onOpenForm={() => {
                    ingredients.saveCredential.reset()
                    setFormSource(connection.id)
                  }}
                  onRemoveToken={() => setRemoving(connection.id)}
                  onModeChange={(mode) => setMode(connection, mode)}
                />
              )}
            </IngredientRow>
          )
        })}
        {unknownConn.map((id) => {
          const tools = withheldFor(withheld, id)
          if (tools.length > 0)
            return (
              <IngredientRow
                key={id}
                name={tools[0]?.source_name || 'A connection you cannot see'}
                kind={{ label: 'Connection', color: 'blue-inverse' }}
                state="Not available to you"
              >
                <WithheldList tools={tools} />
              </IngredientRow>
            )
          const row = unknownConnection(
            id,
            ingredients.connectionsFailed || ingredients.myConnectionsFailed
              ? 'failed'
              : connections === null
                ? null
                : myConnections,
          )
          return (
            <IngredientRow
              key={id}
              name={row.name}
              state={row.state}
              action={
                <span className="tw:inline-flex tw:items-center tw:gap-2">
                  {row.action && (
                    <Button asChild variant="secondary" size="small">
                      <AppLink href={row.action.href}>{row.action.label}</AppLink>
                    </Button>
                  )}
                  {!readOnly && (
                    <RemoveButton
                      label={row.name}
                      onClick={() => onEdit('connections', toggled(agent.connections, id))}
                    />
                  )}
                </span>
              }
            >
              {row.description && <RowText>{row.description}</RowText>}
            </IngredientRow>
          )
        })}
        {strayWithheld.length > 0 && (
          <IngredientRow
            name={strayWithheld[0]?.source_name || 'A connection you cannot see'}
            kind={{ label: 'Connection', color: 'blue-inverse' }}
            state="Not available to you"
            meta={['one of the unavailable connections above']}
          >
            <WithheldList tools={strayWithheld} />
          </IngredientRow>
        )}
        {addButton}
      </>
    )
  })()

  return (
    <BuilderSection
      {...link}
      number={number}
      title={TITLE}
      note="what it can do"
      summary={`${agent.plugins.length + agent.connections.length} enabled`}
      actions={
        !readOnly && (
          <IconButton variant="invisible" size="small" label={`Add to ${TITLE}`} onClick={onAdd}>
            <Plus aria-hidden />
          </IconButton>
        )
      }
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        The tools it can use — plugins, skills and connected systems.
      </p>
      {health && <Note tone="warn">{health}</Note>}
      {ingredients.pluginsPartial && (
        <Note tone="warn">
          Part of the marketplace could not load, so some plugins and skills may be missing — try
          reloading the page.
        </Note>
      )}
      {body}
      {saved && <ToolsetList body={ingredients.toolset.body} failed={ingredients.toolset.failed} />}
      <ConfirmAction
        open={removing !== null}
        title="Remove the agent’s own token?"
        body="The stored token is deleted. From the next call this connection signs in the way it did before."
        confirmLabel="Remove token"
        busy={false}
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) ingredients.deleteCredential(removing)
          setRemoving(null)
        }}
      />
      <ConfirmAction
        open={askOwner !== null}
        title={`Let them use your ${askOwner?.name || 'account'} account?`}
        body="People you share this agent with will act as you there instead of signing in themselves. They see what you see, and whatever they change is changed in your name."
        confirmLabel="Use my account"
        busy={false}
        onCancel={() => setAskOwner(null)}
        onConfirm={() => {
          if (askOwner)
            onEdit('sign_in_modes', withSignInMode(agent.sign_in_modes, askOwner.id, 'owner'))
          setAskOwner(null)
        }}
      />
    </BuilderSection>
  )
}
