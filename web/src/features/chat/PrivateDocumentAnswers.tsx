import { Button, ButtonInline, Card, Collapsible, Label, Textarea } from '@keboola/design'
import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { z } from 'zod'
import type { components } from '../../api/schema'
import { AppLink } from '../../patterns/AppLink'
import { ChatCardActions } from '../../patterns/ChatCards'
import { FactList } from '../../patterns/FactList'
import { bareName, SERVERS } from './artifactResult'
import { errorStatus, type ChatApi } from './api'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

export type ReadPrivateDocumentQuery = ChatApi['privateDocumentQuery']
type Answer = components['schemas']['ExhaustiveResult']

const statusText = {
  closed: '',
  hidden: 'Result hidden. Open it again for a fresh calculation.',
  loading: 'Checking access…',
  unavailable:
    'This result is unavailable. Check your source access or ask Agnes for a fresh result in your private conversation.',
  expired: 'Your session expired. Sign in again to view the result.',
  invalid: 'Agnes could not use this calculation. Ask for a new private document result.',
  unsupported:
    'Some documents cannot support a complete calculation. Ask for a result from supported tables.',
  incomplete:
    'Agnes could not verify a complete answer. Check the selected tables and calculation.',
  incompleteSelection: 'Agnes could not verify every selected name. Check the names and try again.',
  failed: 'The result could not be loaded. Try again.',
  selectionChanged: 'Result cleared because the names changed.',
}

const column = z.string().min(1).max(128)
const maxSelectedNames = 32
const maxSelectedNameLength = 128
const quotePairs = [
  ['"', '"'],
  ['“', '”'],
  ['„', '“'],
  ['«', '»'],
]
const recipeSchema = z
  .object({
    collection_id: z.string().min(1).max(255),
    additional_collection_ids: z.array(z.string().min(1).max(255)).max(7).nullish(),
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
    where_field: column.nullish(),
    where_values: z.array(column).min(1).max(32).nullish(),
  })
  .refine(({ where_field, where_values }) => (where_field == null) === (where_values == null))
const approvedRecipeSchema = z.strictObject({
  collection_id: z.string().min(1).max(255),
  calculation_id: z.string().regex(/^[a-z][a-z0-9_]{0,63}$/),
  calculation_revision: z.string().regex(/^[0-9a-f]{64}$/),
  where_values: z.array(column).min(1).max(32).nullish(),
})
type Recipe = z.infer<typeof recipeSchema> | z.infer<typeof approvedRecipeSchema>

function recipeOf(part: ToolPart): Recipe | null {
  if (
    part.state !== 'output-available' ||
    part.result === undefined ||
    !SERVERS.some((prefix) => part.tool.startsWith(prefix))
  )
    return null
  const result = unwrapped(part.result)
  if (!result || typeof result !== 'object' || Array.isArray(result) || !('render' in result))
    return null
  const name = bareName(part.tool)
  const schema =
    name === 'collections_exhaustive_query' && result.render === 'private_document_query'
      ? recipeSchema
      : name === 'collections_prepare_calculation' &&
          result.render === 'private_approved_document_calculation'
        ? approvedRecipeSchema
        : null
  if (!schema) return null
  const parsed = schema.safeParse(part.args)
  return parsed.success ? parsed.data : null
}

function queryRequest(recipe: Recipe): {
  collectionId: string
  body: Parameters<ReadPrivateDocumentQuery>[2]
} {
  const { collection_id, ...fields } = recipe
  if ('calculation_id' in fields) return { collectionId: collection_id, body: fields }
  const { additional_collection_ids, ...query } = fields
  return {
    collectionId: collection_id,
    body: { query, additional_collection_ids: additional_collection_ids ?? undefined },
  }
}

function PrivateAnswer({
  chatId,
  recipe,
  read,
  question,
}: {
  chatId: string
  recipe: Recipe
  read: ReadPrivateDocumentQuery
  question?: string
}) {
  const request = useRef<AbortController | null>(null)
  const showButton = useRef<HTMLButtonElement>(null)
  const hideButton = useRef<HTMLButtonElement>(null)
  const answer = useRef<HTMLDivElement>(null)
  const [state, setState] = useState<Answer | keyof typeof statusText>('closed')
  const proposedNames = recipe.where_values
  const [selectionText, setSelectionText] = useState(() =>
    question &&
    proposedNames?.every((name) =>
      quotePairs.some(([start, end]) => question.includes(`${start}${name}${end}`)),
    )
      ? [...new Set(proposedNames)].join('\n')
      : '',
  )
  const selectionId = useId()
  const selectionHelpId = useId()
  const confirmedNames = [
    ...new Set(
      selectionText
        .split('\n')
        .map((name) => name.trim())
        .filter(Boolean),
    ),
  ]
  let selectionError: string | undefined
  if (proposedNames != null) {
    if (confirmedNames.length === 0) selectionError = 'Enter the full names to include.'
    else if (
      confirmedNames.length > maxSelectedNames ||
      confirmedNames.some(
        (name) =>
          [...name].length > maxSelectedNameLength ||
          /[\p{C}\p{Z}]/u.test(name.replaceAll(' ', '')),
      )
    ) {
      selectionError = 'Use up to 32 names, each with up to 128 printable characters.'
    }
  }

  const close = useCallback(() => {
    request.current?.abort()
    request.current = null
    const focused = document.activeElement
    if (focused && (focused === hideButton.current || answer.current?.contains(focused))) {
      showButton.current?.focus({ preventScroll: true })
    }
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
    if (request.current || selectionError) return
    const controller = new AbortController()
    request.current = controller
    setState('loading')
    try {
      const confirmedRecipe = proposedNames ? { ...recipe, where_values: confirmedNames } : recipe
      const { collectionId, body } = queryRequest(confirmedRecipe)
      const result = await read(chatId, collectionId, body, controller.signal)
      if (controller.signal.aborted) return
      if (result.status === 'complete') setState(result)
      else if (result.reason === 'scope_unavailable') setState('unavailable')
      else if (proposedNames && result.reason === 'missing_evidence_filter_value') {
        setState('incompleteSelection')
      } else if (
        result.reason === 'unsupported_document' ||
        result.reason === 'unsupported_workbook'
      ) {
        setState('unsupported')
      } else setState('incomplete')
    } catch (error) {
      if (!controller.signal.aborted) {
        const status = errorStatus(error)
        if (status === 401) setState('expired')
        else if (status === 403 || status === 404) setState('unavailable')
        else if (status === 400 || status === 422) setState('invalid')
        else setState('failed')
      }
    } finally {
      if (request.current === controller) request.current = null
    }
  }

  const result = typeof state === 'object' ? state : null
  const selectionLabel =
    'where_field' in recipe ? `Selected values for ${recipe.where_field}` : 'Calculated for'
  const status =
    typeof state === 'object'
      ? state.items.length
        ? 'Private result shown.'
        : 'No matching records.'
      : statusText[state]

  return (
    <Card bordered padding="small" className="tw:flex tw:flex-col tw:gap-2">
      <strong>Private document result</strong>
      {'calculation_id' in recipe ? (
        <p className="tw:text-sm">Approved calculation</p>
      ) : (
        <p className="tw:text-sm">
          {recipe.operation === 'sum' ? 'Total' : recipe.operation === 'join' ? 'Join' : 'List'} ·{' '}
          {recipe.table} · {recipe.field}
          {recipe.where_field && ` · Selected by ${recipe.where_field}`}
        </p>
      )}
      <p className="tw:text-sm tw:text-muted-foreground">
        Use a conversation you own. Agnes makes it private before calculating, so sharing is blocked
        even if no result appears. Results are visible for up to 30 seconds.
      </p>
      {proposedNames && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {question && (
            <p className="tw:text-sm tw:wrap-anywhere">
              <strong>Question</strong> {question}
            </p>
          )}
          <Label htmlFor={selectionId}>Selected names</Label>
          <Textarea
            id={selectionId}
            aria-describedby={selectionHelpId}
            aria-invalid={selectionError !== undefined && selectionText.trim() !== ''}
            value={selectionText}
            onChange={(event) => {
              close()
              setState((current) =>
                current === 'hidden' || current === 'selectionChanged'
                  ? 'selectionChanged'
                  : 'closed',
              )
              setSelectionText(event.target.value)
            }}
          />
          <p id={selectionHelpId} className="tw:text-sm tw:text-muted-foreground">
            Enter the full name of each item you want to include, one per line.
            {selectionError && selectionText.trim() && ` ${selectionError}`}
          </p>
        </div>
      )}
      <ChatCardActions>
        {result && (
          <ButtonInline ref={hideButton} onClick={close}>
            Hide result
          </ButtonInline>
        )}
        {proposedNames ? (
          <Button
            ref={showButton}
            size="small"
            aria-disabled={state === 'loading' || selectionError !== undefined}
            disabledReason={selectionError}
            onClick={() => void show()}
          >
            {result ? 'Refresh result' : 'Confirm names and show result'}
          </Button>
        ) : (
          <ButtonInline
            ref={showButton}
            color="link"
            onClick={() => void show()}
            aria-disabled={state === 'loading'}
          >
            {result ? 'Refresh result' : 'Show private result'}
          </ButtonInline>
        )}
      </ChatCardActions>
      <div role="status" aria-live="polite" className="tw:text-sm">
        {status}
      </div>
      {result && (
        <div ref={answer} className="tw:flex tw:flex-col tw:gap-2 tw:wrap-anywhere">
          {proposedNames && (
            <div>
              <p>{selectionLabel}</p>
              <ul aria-label={selectionLabel}>
                {confirmedNames.map((value) => (
                  <li key={value}>{value}</li>
                ))}
              </ul>
            </div>
          )}
          {result.total != null && (
            <strong>
              {result.total} {result.unit}
            </strong>
          )}
          {result.items.map((item, i) => (
            <div key={i}>
              {item.record_key_parts?.length ? (
                <FactList
                  layout="grid"
                  facts={[
                    {
                      label: 'Record identifier',
                      value: (
                        <ul
                          className="tw:list-disc"
                          style={{ paddingInlineStart: 'var(--space-4)' }}
                        >
                          {item.record_key_parts.map((value, index) => (
                            <li key={index}>{value}</li>
                          ))}
                        </ul>
                      ),
                    },
                    { label: 'Value', value: item.values.slice(1).join(' · ') },
                  ]}
                />
              ) : (
                <span>{item.values.join(' · ')}</span>
              )}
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
  question,
}: {
  chatId: string
  parts: ToolPart[]
  read: ReadPrivateDocumentQuery
  question?: string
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
          question={question}
        />
      )
    )
  })
}
