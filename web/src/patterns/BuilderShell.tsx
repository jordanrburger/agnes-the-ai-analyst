import {
  MessageBubble,
  PromptInput,
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
  SuggestedPrompt,
  ThinkingIndicator,
} from '@keboola/design'
import { useState, type ReactNode } from 'react'
import type { BuilderConversation } from './builder'
import { LeaveGuard } from './leaveGuard'
import { Note } from './Note'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { ProseBlock } from './ProseView'
import { useNarrow } from './useNarrow'
import './patterns.css'

export type {
  BuilderConversation,
  BuilderConversationOptions,
  BuilderMessage,
  BuilderSlot,
  BuilderTurnReply,
  BuilderTurnRequest,
} from './builder'
export { builderErrorText, useBuilderConversation } from './builder'

const BUILDER_STACK_QUERY = '(max-width: 960px)'

export interface BuilderShellProps {
  header: PageHeaderProps
  conversation: BuilderConversation
  intro: string
  config: ReactNode
  configLabel: string
  placeholder?: string
  notes?: ReactNode
  approvals?: ReactNode
  dirty?: boolean
  tabParam?: string
}

function Progress({ conversation }: { conversation: BuilderConversation }) {
  const { slots } = conversation
  if (slots.length === 0) return null
  const known = slots.filter((slot) => slot.known).length
  const open = slots.filter((slot) => !slot.known).map((slot) => slot.label)
  return (
    <p className="builder-shell__progress">
      {known} of {slots.length} settled
      {open.length > 0 && <span> · still open: {open.join(', ')}</span>}
    </p>
  )
}

function Conversation({
  conversation,
  intro,
  placeholder,
  notes,
  approvals,
}: Pick<BuilderShellProps, 'conversation' | 'intro' | 'placeholder' | 'notes' | 'approvals'>) {
  const [value, setValue] = useState('')
  const { messages, suggestions, engine, pending, error, ask, stop } = conversation
  return (
    <section className="builder-shell__chat" aria-label="Conversation">
      <div className="builder-shell__messages" role="log" aria-live="polite">
        <MessageBubble variant="assistant">
          <ProseBlock source={intro} />
        </MessageBubble>
        {messages.map((message, index) => (
          <MessageBubble key={index} variant={message.role}>
            {message.role === 'user' ? message.text : <ProseBlock source={message.text} />}
          </MessageBubble>
        ))}
        {pending && <ThinkingIndicator label="Working on it" />}
        {approvals}
      </div>
      <div className="builder-shell__composer">
        {engine === 'stub' && (
          <Note tone="warn">
            No language model is configured, so the answers here are canned. An admin can set one up
            in server settings.
          </Note>
        )}
        {error && <Note tone="warn">{error}</Note>}
        {notes}
        {suggestions.length > 0 && !pending && (
          <div className="builder-shell__suggestions">
            {suggestions.map((suggestion) => (
              <SuggestedPrompt
                key={suggestion}
                label={suggestion}
                variant="bubble"
                onClick={() => ask(suggestion)}
              />
            ))}
          </div>
        )}
        <PromptInput
          value={value}
          onValueChange={setValue}
          onSend={(text) => {
            ask(text)
            setValue('')
          }}
          onAbort={stop}
          status={pending ? 'streaming' : 'ready'}
          placeholder={placeholder ?? 'Describe what you want to build'}
          minRows={2}
          maxRows={8}
        />
      </div>
    </section>
  )
}

export function BuilderShell({
  header,
  conversation,
  intro,
  config,
  configLabel,
  placeholder,
  notes,
  approvals,
  dirty = false,
  tabParam,
}: BuilderShellProps) {
  const stacked = useNarrow(BUILDER_STACK_QUERY)
  const chat = (
    <Conversation
      conversation={conversation}
      intro={intro}
      placeholder={placeholder}
      notes={notes}
      approvals={approvals}
    />
  )
  const pane = (
    <section className="builder-shell__config" aria-label={configLabel}>
      <Progress conversation={conversation} />
      {config}
    </section>
  )
  return (
    <div className="builder-shell">
      <PageHeader {...header} />
      {stacked ? (
        <div className="builder-shell__stack">
          {chat}
          {pane}
        </div>
      ) : (
        <ResizablePanelGroup orientation="horizontal" className="builder-shell__panes">
          <ResizablePanel defaultSize="42" minSize="28">
            {chat}
          </ResizablePanel>
          <ResizableHandle />
          <ResizablePanel minSize="30">{pane}</ResizablePanel>
        </ResizablePanelGroup>
      )}
      <LeaveGuard dirty={dirty} tabParam={tabParam} />
    </div>
  )
}
