import { MessageBubble, ThinkingIndicator } from '@keboola/design'
import { ChatStarterChips, Composer, Note } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { CHAT_FILE_ACCEPT, attachMeta } from './conversation'
import { AboutNote } from './AboutNote'
import { pickFile } from './pickFile'
import { TurnCard } from './TurnCard'
import { TYPES } from './types'
import { resumedMessage, type Conversation } from './useConversation'
import type { SkillBuilder } from './useSkillBuilder'

const STUB_NOTICE =
  'Scripted stand-in — no AI credential is configured (or AGNES_BUILDER_STUB is set), so the replies are canned. The panel and Save work normally.'
const NO_MODEL_NOTICE =
  'No AI credential is configured on this instance, so the builder cannot draft anything. The panel on the right is hand-editable and Save works normally — or ask an admin to set a model up.'

export function CreateTab({
  builder,
  conversation,
  destination,
}: {
  builder: SkillBuilder
  conversation: Conversation
  destination: string
}) {
  const { type, editing, blank } = builder
  const { transcript, busy, pending, noModel, undo, offer } = conversation
  if (!type) return null
  const config = TYPES[type]
  const cardUp = !busy && (undo !== null || offer !== null)
  const rows = transcript.length
    ? transcript
    : noModel
      ? []
      : [{ role: 'assistant' as const, text: blank ? config.convOpening : resumedMessage(type) }]
  const files = (list: File[]) => {
    const [first, ...rest] = list
    if (first)
      conversation.takeChatFile(
        first,
        list.length,
        rest.map((file) => file.name),
      )
  }
  return (
    <>
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:gap-3 tw:overflow-y-auto">
        {noModel ? (
          <Note tone="warn">{NO_MODEL_NOTICE}</Note>
        ) : (
          conversation.engine === 'stub' && <Note tone="warn">{STUB_NOTICE}</Note>
        )}
        {conversation.trimmed && (
          <Note tone="neutral">
            This conversation got long, so the earliest messages have been dropped — from here and
            from what the assistant remembers. Your draft on the right is unaffected.
          </Note>
        )}
        <AboutNote builder={builder} destination={destination} />
        <div role="log" aria-live="polite" className="tw:flex tw:flex-col tw:gap-3">
          {rows.map((row, index) => (
            <MessageBubble key={index} variant={row.role}>
              {row.role === 'user' ? row.text : <ProseBlock source={row.text} />}
              {row.note && !(cardUp && index === rows.length - 1) && (
                <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{row.note}</p>
              )}
            </MessageBubble>
          ))}
          {busy && (
            <ThinkingIndicator label={transcript.length ? 'Thinking…' : 'Getting started…'} />
          )}
        </div>
        {conversation.error && !noModel && <Note tone="warn">{conversation.error}</Note>}
        <div aria-live="polite">
          {conversation.strip && !busy && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{conversation.strip}</p>
          )}
          <TurnCard builder={builder} conversation={conversation} />
        </div>
      </div>
      {!busy && !noModel && conversation.startersApply && (
        <ChatStarterChips
          items={config.convStarters.map((label) => ({
            id: label,
            label,
            ariaLabel: `Put “${label}” in the message box`,
          }))}
          onPick={(label) => conversation.setComposer(label)}
        />
      )}
      <Composer
        label="Message"
        placeholder={
          noModel
            ? 'No AI is configured here — fill the panel on the right by hand.'
            : pending
              ? 'Add a note, or just send it.'
              : editing
                ? 'Tell me what to change — or attach a file to draft from…'
                : config.convPlaceholder
        }
        value={conversation.composer}
        onChange={conversation.setComposer}
        onSubmit={(text) => void conversation.send(text)}
        busy={busy}
        onStop={conversation.stop}
        sendDisabled={noModel}
        onFiles={files}
        addLabel="Attach a file to the conversation"
        addMenu={[
          {
            id: 'attach',
            label: 'Attach a file',
            hint: 'Read as source material — it will not overwrite what you have written.',
            onSelect: () =>
              pickFile(
                config.source === 'bundle' ? `${CHAT_FILE_ACCEPT},.zip` : CHAT_FILE_ACCEPT,
                (file) => conversation.takeChatFile(file),
              ),
          },
        ]}
        hasAttachments={pending !== null}
        attachments={pending ? [{ id: 'pending', name: pending.name }] : []}
        onRemoveAttachment={conversation.removeFile}
        footer={
          pending ? (
            <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
              {pending.name} · {attachMeta(pending)} — read as source material, it will not
              overwrite what you have written.
            </p>
          ) : undefined
        }
      />
    </>
  )
}
