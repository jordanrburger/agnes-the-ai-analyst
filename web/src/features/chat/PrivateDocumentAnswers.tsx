import { ButtonInline, Card, Collapsible } from '@keboola/design'
import { useCallback, useEffect, useRef, useState } from 'react'
import { z } from 'zod'
import type { components } from '../../api/schema'
import { AppLink } from '../../patterns/AppLink'
import { bareName, SERVERS } from './artifactResult'
import { errorStatus, type ChatApi } from './api'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

export type ReadPrivateDocumentQuery = ChatApi['privateDocumentQuery']
type Answer = components['schemas']['ExhaustiveResult']

const column = z.string().min(1).max(128)
const recipeSchema = z.object({
  collection_id: z.string().min(1).max(255),
  additional_collection_ids: z.array(z.string().min(1).max(255)).max(7).optional(),
  operation: z.enum(['list', 'sum', 'join']),
  table: column,
  key: column,
  field: column,
  unit: column.nullish(),
  unit_field: column.nullish(),
  version_field: column.nullish(),
  join_table: column.nullish(),
  join_key: column.nullish(),
  join_field: column.nullish(),
})
type Recipe = z.infer<typeof recipeSchema>

function recipeOf(part: ToolPart): Recipe | null {
  if (
    part.state !== 'output-available' ||
    part.result === undefined ||
    !SERVERS.some((prefix) => part.tool.startsWith(prefix)) ||
    bareName(part.tool) !== 'collections_exhaustive_query'
  )
    return null
  const result = unwrapped(part.result)
  if (
    !result ||
    typeof result !== 'object' ||
    Array.isArray(result) ||
    !('render' in result) ||
    result.render !== 'private_document_query'
  )
    return null
  const parsed = recipeSchema.safeParse(part.args)
  return parsed.success ? parsed.data : null
}

function PrivateAnswer({
  chatId,
  recipe,
  read,
}: {
  chatId: string
  recipe: Recipe
  read: ReadPrivateDocumentQuery
}) {
  const request = useRef<AbortController | null>(null)
  const [state, setState] = useState<
    Answer | 'closed' | 'hidden' | 'loading' | 'incomplete' | 'failed'
  >('closed')

  const close = useCallback(() => {
    request.current?.abort()
    setState((current) =>
      typeof current === 'object' || current === 'loading' ? 'hidden' : current,
    )
  }, [])

  useEffect(() => {
    const visibility = () => {
      if (document.hidden) close()
    }
    window.addEventListener('blur', close)
    window.addEventListener('pagehide', close)
    document.addEventListener('visibilitychange', visibility)
    return () => {
      request.current?.abort()
      window.removeEventListener('blur', close)
      window.removeEventListener('pagehide', close)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [close])

  useEffect(() => {
    if (typeof state === 'string') return
    const timer = window.setTimeout(close, 30_000)
    return () => window.clearTimeout(timer)
  }, [state, close])

  const show = async () => {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setState('loading')
    const { collection_id, additional_collection_ids, ...query } = recipe
    try {
      const result = await read(
        chatId,
        collection_id,
        { query, additional_collection_ids },
        controller.signal,
      )
      if (!controller.signal.aborted) setState(result.status === 'complete' ? result : 'incomplete')
    } catch (error) {
      if (!controller.signal.aborted) {
        const status = errorStatus(error)
        setState(status >= 400 && status < 500 && status !== 429 ? 'incomplete' : 'failed')
      }
    }
  }

  return (
    <Card bordered padding="small" className="tw:flex tw:flex-col tw:gap-2">
      <strong>Private document result</strong>
      <p className="tw:text-sm">
        {recipe.operation === 'sum' ? 'Total' : recipe.operation === 'join' ? 'Join' : 'List'} ·{' '}
        {recipe.table} · {recipe.field}
      </p>
      <p className="tw:text-sm tw:text-muted-foreground">
        Opening keeps this conversation private. Only you see the result, for 30 seconds.
      </p>
      <div className="tw:flex tw:gap-3">
        <ButtonInline color="link" onClick={() => void show()} disabled={state === 'loading'}>
          {state === 'loading'
            ? 'Checking access…'
            : typeof state === 'object'
              ? 'Refresh result'
              : 'Show private result'}
        </ButtonInline>
        {typeof state === 'object' && <ButtonInline onClick={close}>Hide result</ButtonInline>}
      </div>
      <div role="status" aria-live="polite" className="tw:text-sm">
        {state === 'incomplete' &&
          'Agnes could not verify a complete answer. Check your source access and the selected tables.'}
        {state === 'failed' && 'The result could not be loaded. Try again.'}
        {state === 'hidden' && 'Result hidden. Select Show private result to view it again.'}
      </div>
      {typeof state === 'object' && (
        <div aria-live="polite" className="tw:flex tw:flex-col tw:gap-2 tw:wrap-anywhere">
          {state.total != null && (
            <strong>
              {state.total} {state.unit}
            </strong>
          )}
          {!state.items.length && <p>No matching records.</p>}
          {state.items.map((item, i) => (
            <div key={i}>
              <span>{item.values.join(' · ')}</span>
              <Collapsible>
                <Collapsible.Trigger asChild>
                  <ButtonInline color="link">Source rows ({item.citations.length})</ButtonInline>
                </Collapsible.Trigger>
                <Collapsible.Content>
                  <ul>
                    {item.citations.map((citation, n) => (
                      <li key={n}>
                        <span>
                          {citation.filename || citation.file_id}
                          {citation.sheet && ` · Sheet ${citation.sheet}`}
                          {citation.cells?.length
                            ? ` · cells ${citation.cells.join(', ')}`
                            : citation.line != null && ` · line ${citation.line}`}
                          {` · revision ${citation.revision}`}
                        </span>
                        {citation.source_sha256 && (
                          <Collapsible>
                            <Collapsible.Trigger asChild>
                              <ButtonInline
                                color="link"
                                aria-label={`File checksum (SHA-256) for ${citation.filename || citation.file_id}`}
                              >
                                File checksum (SHA-256)
                              </ButtonInline>
                            </Collapsible.Trigger>
                            <Collapsible.Content className="tw:break-all">
                              {citation.source_sha256}
                            </Collapsible.Content>
                          </Collapsible>
                        )}
                        {citation.source_url && (
                          <AppLink href={citation.source_url} external>
                            Open {citation.filename || citation.file_id}
                          </AppLink>
                        )}
                        <blockquote>{citation.quote}</blockquote>
                      </li>
                    ))}
                  </ul>
                </Collapsible.Content>
              </Collapsible>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

export function PrivateDocumentAnswers({
  chatId,
  parts,
  read,
}: {
  chatId: string
  parts: ToolPart[]
  read: ReadPrivateDocumentQuery
}) {
  return parts.map((part) => {
    const recipe = recipeOf(part)
    return (
      recipe && (
        <PrivateAnswer
          key={JSON.stringify([chatId, part.tool_use_id, recipe])}
          chatId={chatId}
          recipe={recipe}
          read={read}
        />
      )
    )
  })
}
