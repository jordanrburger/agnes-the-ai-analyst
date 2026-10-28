import {
  Button,
  Collapsible,
  Combobox,
  MessageBubble,
  PromptInput,
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
  SuggestedPrompt,
  ThinkingIndicator,
} from '@keboola/design'
import { ChevronRight } from '@keboola/design/icons'
import { useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from 'react'
import { builderErrorText, type BuilderConversation } from './builder'
import { LeaveGuard } from './leaveGuard'
import { Note } from './Note'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { ProseBlock } from './ProseView'
import { matchesAllTerms } from './quickFilter'
import { StateView } from './StateView'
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
export const BUILDER_STACK_WIDTH = 720

function useStacked(ref: RefObject<HTMLElement | null>): boolean {
  const viewportNarrow = useNarrow(BUILDER_STACK_QUERY)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const node = ref.current
    if (!node) return
    const measure = () => setWidth(node.getBoundingClientRect().width)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    return () => observer.disconnect()
  }, [ref])
  return width > 0 ? width <= BUILDER_STACK_WIDTH : viewportNarrow
}

interface BuilderShellBase {
  header: PageHeaderProps
  config: ReactNode
  configLabel: string
  configHint?: string
  dirty?: boolean
  tabParam?: string
  blocked?: BuilderBlocked
}

export interface BuilderConversationLead {
  conversation: BuilderConversation
  intro: string
  placeholder?: string
  notes?: ReactNode
  approvals?: ReactNode
  preview?: never
  chat?: never
  chatLabel?: never
}

export interface BuilderPreview {
  label: string
  hint?: string
  children: ReactNode
}

export interface BuilderPreviewLead {
  preview: BuilderPreview
  conversation?: never
  intro?: never
  placeholder?: never
  notes?: never
  approvals?: never
  chat?: never
  chatLabel?: never
}

export interface BuilderChatLead {
  chat: ReactNode
  chatLabel: string
  conversation?: never
  preview?: never
  intro?: never
  placeholder?: never
  notes?: never
  approvals?: never
}

type BuilderLead = BuilderConversationLead | BuilderPreviewLead | BuilderChatLead

export type BuilderShellProps = BuilderShellBase & BuilderLead

export type BuilderShellContent = Omit<BuilderShellBase, 'header'> & BuilderLead

export interface BuilderBlocked {
  message: ReactNode
  action?: { label: string; href: string }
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
}: Omit<BuilderConversationLead, 'preview'>) {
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
                icon={<></>}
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

export interface BuilderSectionProps {
  number: number
  title: string
  summary?: ReactNode
  defaultOpen?: boolean
  actions?: ReactNode
  children: ReactNode
}

export function BuilderSection({
  number,
  title,
  summary,
  defaultOpen = true,
  actions,
  children,
}: BuilderSectionProps) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <Collapsible open={open} onOpenChange={setOpen} className="builder-section">
      <div className="builder-section__head">
        <Collapsible.Trigger className="builder-section__toggle">
          <span className="builder-section__number" aria-hidden>
            {number}
          </span>
          <h3>{title}</h3>
          {summary && <span className="builder-section__summary">{summary}</span>}
          <ChevronRight className="builder-section__chevron" aria-hidden />
        </Collapsible.Trigger>
        {actions && <div className="builder-section__actions">{actions}</div>}
      </div>
      <Collapsible.Content forceMount hidden={!open}>
        <div className="builder-section__body">{children}</div>
      </Collapsible.Content>
    </Collapsible>
  )
}

export interface BuilderItemProps {
  title: ReactNode
  actions?: ReactNode
  children: ReactNode
}

export function BuilderItem({ title, actions, children }: BuilderItemProps) {
  return (
    <div className="builder-item">
      <div className="builder-item__head">
        <strong>{title}</strong>
        {actions}
      </div>
      {children}
    </div>
  )
}

export interface BuilderLinkOption {
  value: string
  label: string
}

export interface BuilderLinkProps {
  subject: string
  label: string
  choiceLabel: string
  submitLabel?: string
  busyLabel?: string
  empty: string
  loadError: string
  load: () => Promise<BuilderLinkOption[]>
  link: (value: string) => Promise<ReactNode>
}

type LinkStep =
  | { kind: 'idle' }
  | { kind: 'loading' }
  | { kind: 'failed' }
  | { kind: 'choosing'; options: BuilderLinkOption[] }
  | { kind: 'done'; message: ReactNode }

export function BuilderLink({
  subject,
  label,
  choiceLabel,
  submitLabel = 'Link',
  busyLabel = 'Linking…',
  empty,
  loadError,
  load,
  link,
}: BuilderLinkProps) {
  const [step, setStep] = useState<LinkStep>({ kind: 'idle' })
  const [chosen, setChosen] = useState<BuilderLinkOption | null>(null)
  const [linking, setLinking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [shownFor, setShownFor] = useState(subject)
  if (shownFor !== subject) {
    setShownFor(subject)
    setStep({ kind: 'idle' })
    setChosen(null)
    setError(null)
  }

  const open = () => {
    setStep({ kind: 'loading' })
    load()
      .then((options) => setStep({ kind: 'choosing', options }))
      .catch(() => setStep({ kind: 'failed' }))
  }
  const submit = () => {
    if (!chosen) return
    setLinking(true)
    setError(null)
    link(chosen.value)
      .then((message) => setStep({ kind: 'done', message }))
      .catch((reason: unknown) => setError(builderErrorText(reason)))
      .finally(() => setLinking(false))
  }

  if (step.kind === 'idle')
    return (
      <div className="builder-link">
        <Button variant="secondary" onClick={open}>
          {label}
        </Button>
      </div>
    )
  if (step.kind === 'loading') return <StateView state="loading" message={choiceLabel} />
  if (step.kind === 'failed')
    return (
      <Note tone="warn" action={{ label: 'Try again', onClick: open }}>
        {loadError}
      </Note>
    )
  if (step.kind === 'done') return <Note tone="neutral">{step.message}</Note>
  if (step.options.length === 0) return <Note tone="neutral">{empty}</Note>
  return (
    <div className="builder-link">
      <div className="builder-link__row">
        <Combobox<BuilderLinkOption>
          aria-label={choiceLabel}
          placeholder={choiceLabel}
          items={step.options}
          value={chosen}
          disabled={linking}
          filter={(option, query) => matchesAllTerms(option.label, query)}
          itemToStringLabel={(option) => option.label}
          isItemEqualToValue={(a, b) => a.value === b.value}
          onValueChange={(next) => setChosen(next ?? null)}
        />
        <Button variant="primary" disabled={!chosen || linking} onClick={submit}>
          {linking ? busyLabel : submitLabel}
        </Button>
      </div>
      {error && <Note tone="warn">{error}</Note>}
    </div>
  )
}

function Blocked({ blocked }: { blocked: BuilderBlocked }) {
  const { action } = blocked
  return (
    <div className="builder-shell__blocked">
      <StateView
        state="blocked"
        message={blocked.message}
        action={
          action && (
            <Button asChild variant="secondary">
              <a href={action.href}>{action.label}</a>
            </Button>
          )
        }
      />
    </div>
  )
}

function Pane({
  label,
  hint,
  progress,
  children,
}: {
  label: string
  hint?: string
  progress?: ReactNode
  children: ReactNode
}) {
  return (
    <section className="builder-shell__config" aria-label={label}>
      <header className="builder-shell__config-head">
        <h2>{label}</h2>
        {hint && <p>{hint}</p>}
        {progress}
      </header>
      <div className="builder-shell__config-body">{children}</div>
    </section>
  )
}

export function BuilderShell(props: BuilderShellProps) {
  const { header, config, configLabel, configHint, dirty = false, tabParam, blocked } = props
  const shellRef = useRef<HTMLDivElement>(null)
  const stacked = useStacked(shellRef)
  if (blocked)
    return (
      <div className="builder-shell" ref={shellRef}>
        <PageHeader {...header} />
        <Blocked blocked={blocked} />
        <LeaveGuard dirty={dirty} tabParam={tabParam} />
      </div>
    )
  const lead =
    props.chatLabel !== undefined ? (
      <section
        className="builder-shell__chat builder-shell__chat--framed"
        aria-label={props.chatLabel}
      >
        {props.chat}
      </section>
    ) : props.preview ? (
      <Pane label={props.preview.label} hint={props.preview.hint}>
        {props.preview.children}
      </Pane>
    ) : (
      <Conversation
        conversation={props.conversation}
        intro={props.intro}
        placeholder={props.placeholder}
        notes={props.notes}
        approvals={props.approvals}
      />
    )
  const pane = (
    <Pane
      label={configLabel}
      hint={configHint}
      progress={props.conversation && <Progress conversation={props.conversation} />}
    >
      {config}
    </Pane>
  )
  const chatVariant = props.chatLabel !== undefined
  const body = stacked ? (
    <div className="builder-shell__stack">
      {lead}
      {pane}
    </div>
  ) : (
    <ResizablePanelGroup orientation="horizontal" className="builder-shell__panes">
      <ResizablePanel defaultSize="42" minSize="28">
        {lead}
      </ResizablePanel>
      <ResizableHandle />
      <ResizablePanel minSize="30">{pane}</ResizablePanel>
    </ResizablePanelGroup>
  )
  const classes = ['builder-shell']
  if (chatVariant) classes.push('builder-shell--chat')
  if (chatVariant && !stacked) classes.push('builder-shell--pinned')
  return (
    <div className={classes.join(' ')} ref={shellRef}>
      <PageHeader {...header} />
      {chatVariant ? <div className="builder-shell__body">{body}</div> : body}
      <LeaveGuard dirty={dirty} tabParam={tabParam} />
    </div>
  )
}
