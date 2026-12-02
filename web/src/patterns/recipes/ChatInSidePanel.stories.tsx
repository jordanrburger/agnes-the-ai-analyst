import type { Meta, StoryObj } from '@storybook/react-vite'
import { useState } from 'react'
import { expect, userEvent, waitFor, within } from 'storybook/test'
import { ThreadEnd } from '../../features/agnes-panel/panel'
import { AskThreadView } from '../../features/ask-dock/AskAnswerCard'
import { AskComposer } from '../../features/ask-dock/AskComposer'
import { useAskThread } from '../../features/ask-dock/useAskThread'
import { Info } from '@keboola/design/icons'
import { AskAgnesButton, IndexBody, KindTile, ViewerPage } from '..'
import { loaded } from '../fixtures/archetypes'
import { DATASETS, formatRows, type Dataset } from '../fixtures/catalog'
import { RECIPE_CHAT_ID, recipeApi, recipeSocket } from '../fixtures/recipes'

const BRAND = 'Agnes'
const AGNES_PANEL = 'agnes'
const DETAILS_PANEL = 'details'
const RECORD = { title: 'Sales datasets' }

function useRecipeChat() {
  const [api] = useState(recipeApi)
  return useAskThread(api, {
    scope: RECIPE_CHAT_ID,
    resume: async () => RECIPE_CHAT_ID,
    socket: recipeSocket,
  })
}

function ChatInSidePanel({ initialOpen = true }: { initialOpen?: boolean }) {
  const [panel, setPanel] = useState<string | null>(initialOpen ? AGNES_PANEL : null)
  const [picked, setPicked] = useState<string | null>(null)
  const thread = useRecipeChat()
  return (
    <ViewerPage
      query={loaded(RECORD)}
      loading="Loading"
      notFound="This page no longer exists."
      panel={panel}
      onPanelChange={setPanel}
      bar={(record) => ({
        back: { href: '/', label: 'Back' },
        lead: <KindTile kind="data" size={28} />,
        title: record.title,
        panelEntry: { tab: DETAILS_PANEL, text: 'Details', icon: <Info aria-hidden size={16} /> },
        assistant: (
          <AskAgnesButton
            look="pill"
            label={BRAND}
            tooltip="Ask about this page"
            onClick={() => setPanel(panel === AGNES_PANEL ? null : AGNES_PANEL)}
          />
        ),
      })}
      canvas={() => (
        <IndexBody<Dataset>
          columns={[
            { id: 'name', header: 'Name', cell: (d) => d.name },
            { id: 'domain', header: 'Domain', cell: (d) => d.domain },
            {
              id: 'rows',
              header: 'Rows',
              className: 'num',
              headClassName: 'num',
              cell: (d) => formatRows(d.rows),
              compact: 'hide',
            },
          ]}
          rows={DATASETS}
          rowKey={(d) => d.id}
          state="ready"
          selectedKey={picked}
          onRowActivate={(d) => setPicked(d.id)}
          messages={{ loading: 'Loading datasets', empty: 'No datasets yet.' }}
        />
      )}
      panels={() => [
        {
          value: AGNES_PANEL,
          label: BRAND,
          body: (
            <>
              <AskThreadView thread={thread} brand={BRAND} />
              <ThreadEnd follow={`${thread.history.length}:${thread.answer?.question ?? ''}`} />
            </>
          ),
          footer: (
            <AskComposer
              thread={thread}
              label={`Ask ${BRAND} about this page`}
              onAsk={(question) => void thread.ask(question)}
            />
          ),
        },
        {
          value: DETAILS_PANEL,
          label: 'Details',
          body: <p>8 datasets, owned by the sales team.</p>,
        },
      ]}
    />
  )
}

const meta = {
  title: 'Recipes/Chat in a side panel',
  component: ChatInSidePanel,
  parameters: {
    layout: 'fullscreen',
    sheet: true,
    docs: {
      description: {
        component:
          'A conversation about the record on screen, beside it, while the record stays usable: `ViewerPage` with a panel whose `body` is `AskThreadView` followed by `ThreadEnd` (it follows a new reply while the reader is at the bottom) and whose `footer` is `AskComposer`, both driven by `useAskThread` (the Ask thread parts from `features/ask-dock`), opened from the bar’s `AskAgnesButton` while the record’s own panel keeps the bar’s panel toggle (D73, D74). The panel docks beside the canvas and never covers it (D78); the thread scrolls and the composer stays pinned inside the panel’s own padding. Never a fixed height from `100vh` minus a number, a negative margin to reach the edge, or a floating field with no room kept under the thread. A chat docked beside a list or any other page is not allowed yet: only the workflow designer has one (D37, D93), and a second needs a pattern proposal (D47).',
      },
    },
  },
} satisfies Meta<typeof ChatInSidePanel>

export default meta
type Story = StoryObj<typeof meta>

const scrollerOf = (el: HTMLElement): HTMLElement | null => {
  for (let at = el.parentElement; at; at = at.parentElement)
    if (['auto', 'scroll'].includes(getComputedStyle(at).overflowY)) return at
  return null
}

const panelOf = async (canvasElement: HTMLElement) =>
  within(canvasElement).queryByRole('region', { name: BRAND }) ??
  (await within(document.body).findByRole('dialog', { name: BRAND }))

export const Open: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    const panel = await panelOf(canvasElement)
    await within(panel).findByText(/John Smith owns it/)
    if (panel.getAttribute('role') === 'region') {
      await userEvent.click(canvas.getByRole('row', { name: /Sales orders/ }))
      await waitFor(() => expect(panel).toBeVisible())
    }
    const box = within(panel).getByRole('textbox', { name: /Ask Agnes about/ })
    await userEvent.type(box, 'Where should a new analyst start?{Enter}')
    const reply = await within(panel).findByText(
      /this panel stays where it is/,
      {},
      { timeout: 4000 },
    )
    await waitFor(() => expect(box).toHaveValue(''))
    const scroller = scrollerOf(reply)
    if (!scroller) throw new Error('The reply is not inside a scrolling thread.')
    await waitFor(() => {
      const line = reply.getBoundingClientRect()
      const view = scroller.getBoundingClientRect()
      expect(line.bottom).toBeGreaterThan(view.top)
      expect(line.bottom).toBeLessThanOrEqual(view.bottom + 1)
    })
  },
}

export const Closed: Story = {
  args: { initialOpen: false },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement)
    await userEvent.click(await canvas.findByRole('button', { name: /^Agnes/ }))
    await within(document.body).findByText(/John Smith owns it/)
  },
}
