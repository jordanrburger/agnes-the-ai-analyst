import '../../randomUuidPolyfill'
import '../../styles.css'
import './decision-panel.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QuestionPanelIsland } from './QuestionPanelIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="decision-panel"]')
if (mount) {
  createRoot(mount).render(
    <StrictMode>
      <QuestionPanelIsland mount={mount} />
    </StrictMode>,
  )
}
