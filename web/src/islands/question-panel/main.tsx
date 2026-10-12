import '../../styles.css'
import './question-panel.css'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { QuestionPanelIsland } from './QuestionPanelIsland'

const mount = document.querySelector<HTMLElement>('[data-agnes-island="question-panel"]')
if (mount) {
  createRoot(mount).render(
    <StrictMode>
      <QuestionPanelIsland mount={mount} />
    </StrictMode>,
  )
}
