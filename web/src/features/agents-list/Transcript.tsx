import { ButtonInline, MessageBubble, ToolCallChip } from '@keboola/design'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { CodeBlock, StateView } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { readableReply } from '../workflows/activityModel'
import type { AgentsListApi, TranscriptMessage } from './api'

type Part = Record<string, unknown>

const text = (p: Part) => (typeof p.text === 'string' ? p.text : '')
const json = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v, null, 2))

function toolLabel(p: Part): string {
  const name = String(p.tool ?? 'a tool')
    .replace(/^mcp__[^_]+__/, '')
    .replace(/[_-]+/g, ' ')
  return p.is_error ? `${name} failed` : `Ran ${name}`
}

function ToolPart({ part }: { part: Part }) {
  const [open, setOpen] = useState(false)
  const state =
    part.is_error || part.state === 'output-error'
      ? 'error'
      : part.state === 'input-available'
        ? 'processing'
        : 'done'
  const sql =
    typeof (part.args as Part | undefined)?.sql === 'string'
      ? String((part.args as Part).sql)
      : null
  return (
    <div className="run-transcript__tool">
      <ToolCallChip label={toolLabel(part)} state={state} onClick={() => setOpen((v) => !v)} />
      {open ? (
        <div className="run-transcript__tool-body">
          <CodeBlock label="What it ran" code={sql ?? json(part.args ?? {})} />
          {'result' in part ? <CodeBlock label="What came back" code={json(part.result)} /> : null}
        </div>
      ) : null}
    </div>
  )
}

function Message({ message }: { message: TranscriptMessage }) {
  const parts = (message.parts ?? []) as Part[]
  const body = parts.map((p, i) =>
    p.type === 'tool' ? (
      <ToolPart key={i} part={p} />
    ) : p.notice ? (
      <p key={i} className="run-transcript__notice">
        {text(p)}
      </p>
    ) : text(p) ? (
      <ProseBlock
        key={i}
        source={message.role === 'assistant' ? readableReply(text(p)) : text(p)}
      />
    ) : null,
  )
  return (
    <MessageBubble variant={message.role === 'user' ? 'user' : 'assistant'}>
      {body}
      {message.parts_omitted ? (
        <p className="run-transcript__notice">{message.parts_omitted} more steps not shown</p>
      ) : null}
    </MessageBubble>
  )
}

export function useRunTranscript(
  client: AgentsListApi,
  slug: string,
  runId: string,
  enabled = true,
) {
  return useInfiniteQuery({
    queryKey: ['agent-run-transcript', slug, runId],
    queryFn: ({ pageParam }) => client.transcript(slug, runId, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    retry: false,
    enabled,
  })
}

export function Transcript({
  client,
  slug,
  runId,
  kept = true,
}: {
  client: AgentsListApi
  slug: string
  runId: string
  kept?: boolean
}) {
  const pages = useRunTranscript(client, slug, runId, kept)
  const none = <p className="run-transcript__notice">This run didn't keep a conversation.</p>
  if (!kept) return none
  if (pages.isPending) return <StateView state="loading" message="Loading the conversation…" />
  if (pages.isError)
    return <p className="run-transcript__notice">The conversation could not be loaded.</p>
  const first = pages.data.pages[0]
  const messages = pages.data.pages.flatMap((p) => p.messages)
  if (first?.scope === 'unavailable')
    return <p className="run-transcript__notice">This conversation is no longer available.</p>
  if (!first || messages.length === 0) return none
  return (
    <div className="run-transcript">
      {messages.map((m) => (
        <Message key={m.id} message={m} />
      ))}
      {pages.hasNextPage ? (
        <ButtonInline variant="link-reverse" onClick={() => void pages.fetchNextPage()}>
          {pages.isFetchingNextPage ? 'Getting the rest…' : 'Show the rest of the conversation'}
        </ButtonInline>
      ) : null}
    </div>
  )
}
