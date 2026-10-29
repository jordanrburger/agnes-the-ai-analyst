import { useState } from 'react'
import { Segmented } from '../../patterns/Segmented'
import { CreateTab } from './CreateTab'
import { PreviewCard } from './PreviewCard'
import type { Conversation } from './useConversation'
import type { SkillBuilder } from './useSkillBuilder'

type Tab = 'create' | 'preview'

export function ConversationPane({
  builder,
  conversation,
  destination,
}: {
  builder: SkillBuilder
  conversation: Conversation
  destination: string
}) {
  const [tab, setTab] = useState<Tab>('create')
  return (
    <div className="tw:flex tw:h-full tw:min-h-0 tw:flex-col tw:gap-3 tw:p-4">
      <Segmented
        type="single"
        size="small"
        aria-label="Builder pane"
        value={tab}
        onValueChange={(value: string) => {
          if (value === 'create' || value === 'preview') setTab(value)
        }}
      >
        <Segmented.Item value="create">Create</Segmented.Item>
        <Segmented.Item value="preview">Preview</Segmented.Item>
      </Segmented>
      {tab === 'create' ? (
        <CreateTab builder={builder} conversation={conversation} destination={destination} />
      ) : (
        <PreviewCard builder={builder} />
      )}
    </div>
  )
}
