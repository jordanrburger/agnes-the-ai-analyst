import { useEffect } from 'react'
import type { ApiClient } from '../../api/client'
import { DeckPreviewPane } from '../../deck-preview/DeckPreviewPane'
import '../../deck-preview/styles'
import { useDeck } from '../../deck-preview/useDeck'
import { useNarrow } from '../../patterns/useNarrow'
import { useConversationActive } from '../agent-conversation/host'
import type { DeckPane as Pane } from './useDeckPane'

export const DeckPane = ({ api, pane }: { api: ApiClient; pane: Pane }) => {
  const phone = useNarrow('(max-width: 768px)')
  const active = useConversationActive()
  const { target, revision, retryRevision, bump } = pane
  const deck = useDeck(api, target, revision, revision === retryRevision)

  useEffect(() => {
    document.addEventListener('agnes:turn-end', bump)
    return () => document.removeEventListener('agnes:turn-end', bump)
  }, [bump])

  if (!target) return null
  return (
    <div
      className={
        phone ? 'deck-host tw:fixed tw:inset-0 tw:bg-background' : 'deck-host tw:h-full tw:min-h-0'
      }
      style={phone ? { zIndex: 1000 } : undefined}
    >
      <DeckPreviewPane
        target={target}
        deck={deck.data}
        error={deck.error}
        onClose={pane.close}
        onSlideMissing={bump}
        onRetry={pane.retry}
        onSwitch={pane.switchTo}
        active={active}
      />
    </div>
  )
}
