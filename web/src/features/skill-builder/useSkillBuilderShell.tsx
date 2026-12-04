import { Button } from '@keboola/design'
import { useState } from 'react'
import type { BuilderShellProps } from '../../patterns'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { ConfigPane } from './ConfigPane'
import { ConfigProgress } from './ConfigProgress'
import { HeaderButton } from './HeaderButton'
import { ConversationPane, type ConversationTab } from './ConversationPane'
import { publishBlocker, progress, type ProgressStage } from './model'
import { takeChatFiles } from './takeChatFiles'
import { TypeMenu } from './TypeMenu'
import { NO_REVIEW_TEXT, TYPES, type Home } from './types'
import { libraryHref } from './useSaveFlow'
import type { Conversation } from './useConversation'
import type { SkillBuilder } from './useSkillBuilder'

const BUSY_LABEL = { check: 'Checking…', save: 'Saving…', precheck: 'Reviewing with AI…' }

export function useSkillBuilderShell(
  builder: SkillBuilder,
  conversation: Conversation,
  home: Home,
  destination: string,
): BuilderShellProps {
  const [tab, setTab] = useState<ConversationTab>('create')
  const { type, draft, subject, editing, justSaved, reviewing, ready, slots, flow } = builder
  const config = type ? TYPES[type] : null
  const busy = flow.busy
  const blocked = !subject
    ? ''
    : reviewing
      ? 'This item is with the reviewer.'
      : ready
        ? ''
        : `Add ${publishBlocker(subject)} first.`
  const stage: ProgressStage = reviewing
    ? { kind: 'reviewing' }
    : justSaved
      ? { kind: 'saved', destination }
      : editing?.blockedReason
        ? { kind: 'held', reason: editing.blockedReason }
        : { kind: 'form' }
  const line = subject ? progress(subject, stage) : null
  const name = draft.name.trim()
  const title = !config
    ? 'Builder'
    : editing
      ? `${name || config.newTitle} — editing`
      : name || config.newTitle

  const check = config && !justSaved && (
    <HeaderButton
      label={config.checkLabel}
      busy={busy === 'check' ? BUSY_LABEL.check : null}
      reason={blocked}
      onClick={() => void flow.runCheck()}
    />
  )
  const primary = !config ? undefined : justSaved ? (
    <Button variant="primary" onClick={builder.buildAnother}>
      Build another {justSaved.label}
    </Button>
  ) : (
    <HeaderButton
      primary
      label={editing ? 'Save changes' : 'Save to Library'}
      busy={busy === 'save' ? BUSY_LABEL.save : busy === 'precheck' ? BUSY_LABEL.precheck : null}
      reason={(editing?.blockedReason ?? '') || blocked}
      onClick={() => void flow.save()}
    />
  )
  const menu: OverflowMenuItem[] = !type
    ? []
    : justSaved
      ? [
          { label: `Open in ${home.label}`, href: libraryHref(justSaved.id) },
          ...(type === 'skill'
            ? [
                {
                  label: 'Check MCP availability',
                  href: `/marketplace/flea/${encodeURIComponent(justSaved.id)}?from=skills#mcp-availability`,
                },
              ]
            : []),
        ]
      : editing
        ? [{ label: 'Cancel', href: libraryHref(editing.id) }]
        : [
            { label: 'Save draft', onSelect: builder.saveDraft },
            ...(slots[type]
              ? [{ label: 'Discard draft', onSelect: builder.askDiscard, danger: true }]
              : []),
          ]

  return {
    header: {
      title,
      back: { href: home.href, label: home.label },
      badges: type && !editing ? <TypeMenu type={type} onChoose={builder.chooseType} /> : undefined,
      status:
        builder.noReview && builder.noReviewDismissed
          ? { label: 'No automated review', tone: 'unavailable', hint: NO_REVIEW_TEXT }
          : undefined,
      secondaryAction: check || undefined,
      primaryAction: primary,
      menu,
      menuLabel: `More actions for ${title}`,
    },
    configLabel: 'Configuration',
    configHint: config
      ? `everything this ${config.label.toLowerCase()} is, editable by hand`
      : undefined,
    configAside: line && <ConfigProgress lead={line.lead} text={line.text} />,
    config: <ConfigPane builder={builder} home={home} destination={destination} />,
    chatLabel: 'Builder conversation',
    chatDrop: {
      onFiles: (files) => takeChatFiles(conversation, files),
      disabled: tab !== 'create',
    },
    chat: (
      <ConversationPane
        builder={builder}
        conversation={conversation}
        destination={destination}
        tab={tab}
        onTab={setTab}
      />
    ),
  }
}
