import { Note, StateView } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import type { Toolset } from './ingredients'
import { IngredientRow, RowText } from './IngredientRow'

function ToolsetBody({ body }: { body: Toolset }) {
  if (body.check === 'failed')
    return (
      <Note tone="danger">
        Could not check this agent’s tools: {body.message || body.code || ''}
      </Note>
    )
  if (body.check === 'not_supported')
    return <Note tone="neutral">Not checked: {body.message || ''}</Note>
  if (body.tools.length === 0 && body.sources.length === 0 && !body.hidden_unavailable)
    return <RowText>This agent uses no tools from connected systems.</RowText>
  return (
    <>
      {body.tools.map((tool) => (
        <IngredientRow
          key={tool.tool_id}
          name={<code>{tool.name}</code>}
          state={tool.status === 'available' ? 'Works' : 'Not available'}
          meta={[
            `${tool.source_name}${tool.asks_approval ? ' · you may be asked to approve each use' : ''}`,
          ]}
        >
          {tool.status !== 'available' && (
            <RowText warn>{`${tool.message || ''} ${tool.remedy || ''}`.trim()}</RowText>
          )}
        </IngredientRow>
      ))}
      {body.sources.map((source, index) => (
        <IngredientRow
          key={`${source.source_id ?? ''}-${index}`}
          name={source.source_name || 'A connection'}
          state="Not available"
        >
          <RowText warn>{source.message}</RowText>
        </IngredientRow>
      ))}
      {body.hidden_unavailable > 0 && (
        <RowText warn>
          {body.hidden_unavailable} more tool(s) are unavailable; the agent’s owner can say why.
        </RowText>
      )}
    </>
  )
}

export function ToolsetList({ body, failed }: { body: Toolset | null; failed: boolean }) {
  return (
    <BuilderItem
      title={
        <>
          Tools for you{' '}
          <span className="tw:text-xs tw:font-normal tw:text-muted-foreground">
            tools from connected systems, checked when you opened this agent
          </span>
        </>
      }
    >
      {failed ? (
        <Note tone="danger">Could not check this agent’s tools right now.</Note>
      ) : body ? (
        <ToolsetBody body={body} />
      ) : (
        <StateView state="loading" message="Checking…" />
      )}
    </BuilderItem>
  )
}
