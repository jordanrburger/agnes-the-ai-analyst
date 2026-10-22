import { Skeleton } from '@keboola/design'
import { Sparkles } from '@keboola/design/icons'
import { useRef, useState } from 'react'
import { AppLink } from './AppLink'
import { Composer, type ComposerAttachment, type ComposerMenuItem } from './Composer'
import './patterns.css'
import './LandingPage.css'

export type AskSuggestionTone = 'good' | 'info' | 'violet' | 'bad' | 'neutral'

export interface AskSuggestion {
  id: string
  label: string
  href?: string
  reason?: string
  tone?: AskSuggestionTone
}

export interface AskBarProps {
  label: string
  placeholder: string
  value: string
  onChange: (value: string) => void
  onSend: (text: string) => void
  asking?: boolean
  suggestions?: AskSuggestion[]
  suggestionsLoading?: number
  addMenu?: ComposerMenuItem[]
  attachments?: ComposerAttachment[]
  onFiles?: (files: File[]) => void
  onRemoveAttachment?: (id: string) => void
}

function PromptBody({ suggestion }: { suggestion: AskSuggestion }) {
  return (
    <>
      <span className="ask-prompt__text">{suggestion.label}</span>
      {suggestion.reason && (
        <span className="ask-prompt__reason">
          <span
            className="ask-prompt__dot"
            data-tone={suggestion.tone ?? 'neutral'}
            aria-hidden="true"
          />
          <span className="ask-prompt__reason-text">{suggestion.reason}</span>
        </span>
      )}
    </>
  )
}

export function AskBar({
  label,
  placeholder,
  value,
  onChange,
  onSend,
  asking = false,
  suggestions = [],
  suggestionsLoading = 0,
  addMenu,
  attachments = [],
  onFiles,
  onRemoveAttachment,
}: AskBarProps) {
  const picker = useRef<HTMLInputElement | null>(null)
  const [accept, setAccept] = useState('')
  const menu = addMenu?.map((item) =>
    item.accept !== undefined && onFiles
      ? {
          ...item,
          onSelect: () => {
            setAccept(item.accept ?? '')
            queueMicrotask(() => picker.current?.click())
          },
        }
      : item,
  )
  return (
    <div className="ask-bar">
      {onFiles && (
        <input
          ref={picker}
          type="file"
          multiple
          hidden
          accept={accept}
          onChange={(event) => {
            onFiles(event.target.files ? [...event.target.files] : [])
            event.target.value = ''
          }}
        />
      )}
      <Composer
        size="large"
        lead={menu && menu.length > 0 ? undefined : <Sparkles size={18} />}
        addMenu={menu}
        addLabel="Add files or artifacts"
        label={label}
        placeholder={placeholder}
        value={value}
        onChange={onChange}
        onSubmit={onSend}
        busy={asking}
        onFiles={onFiles}
        hasAttachments={attachments.length > 0}
        attachments={attachments}
        onRemoveAttachment={onRemoveAttachment}
      />
      {suggestionsLoading > 0 && (
        <div className="ask-bar__prompts" aria-busy="true" aria-label="Loading suggestions">
          {Array.from({ length: suggestionsLoading }, (_, i) => (
            <span key={i} className="ask-prompt" data-skeleton="">
              <Skeleton className="ask-prompt__skeleton-line" />
              <Skeleton className="ask-prompt__skeleton-reason" />
            </span>
          ))}
        </div>
      )}
      {suggestionsLoading === 0 && suggestions.length > 0 && (
        <div className="ask-bar__prompts" role="group" aria-label="Suggestions">
          {suggestions.map((s) =>
            s.href ? (
              <AppLink key={s.id} href={s.href} className="ask-prompt">
                <PromptBody suggestion={s} />
              </AppLink>
            ) : (
              <button
                key={s.id}
                type="button"
                className="ask-prompt"
                disabled={asking}
                onClick={() => onSend(s.label)}
              >
                <PromptBody suggestion={s} />
              </button>
            ),
          )}
        </div>
      )}
    </div>
  )
}
