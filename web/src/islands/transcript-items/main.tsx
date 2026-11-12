import '../../randomUuidPolyfill'
import '../../styles.css'
import './transcript-items.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { TranscriptItemsIsland } from './TranscriptItemsIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="transcript-items"]')
if (mount) {
  createRoot(mount).render(
    <StrictMode>
      <TranscriptItemsIsland mount={mount} />
    </StrictMode>,
  )
}
