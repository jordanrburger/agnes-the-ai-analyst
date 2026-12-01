import userEvent from '@testing-library/user-event'
import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { workflowMenu } from './listCards'
import {
  APPROVAL,
  LIST,
  RUN_LIVE,
  RUN_LIVE_DETAIL,
  SHOW,
  VERSION_1,
  WF_ID,
} from './testing/fixtures'
import { json, renderAt, stubFetch } from './testing/harness'

vi.mock('../../patterns/FlowDiagram', () => ({
  FlowDiagram: ({ nodes }: { nodes: { id: string; title: string }[] }) => (
    <ul data-testid="diagram">
      {nodes.map((node) => (
        <li key={node.id}>{node.title}</li>
      ))}
    </ul>
  ),
}))

stubFetch()

const PAGE = `/workflows/${WF_ID}`
const READER = { id: 'u-reader', email: 'reader@example.com' }
const RUN_TWO = { ...RUN_LIVE, id: 'run-two', created_at: '2026-10-27T09:00:00Z' }
const NOT_FOUND = () => json({ detail: { error: 'not_found', message: 'no such run' } }, 404)

describe('workflow page links', () => {
  it('sends a Reader approver from an approvals link to the design with the way to the Inbox, not to a run', async () => {
    const rendered = renderAt(
      `${PAGE}?tab=approvals`,
      {
        [`GET /api/workflows/${WF_ID}`]: () =>
          json({ ...SHOW, owner_user_id: 'u-owner', can_manage: false }),
      },
      READER,
    )
    await waitFor(() => expect(rendered.router.state.location.search).toEqual({ tab: 'diagram' }))
    const line = await screen.findByRole('link', { name: /Waiting for you/ })
    expect(line).toHaveAttribute('href', '/inbox')
  })

  it('says other runs still wait while one waiting run is shown, and links to the next one', async () => {
    renderAt(`${PAGE}?tab=runs&run=run-live`, {
      [`GET /api/workflows/${WF_ID}/runs`]: () => json({ data: [RUN_LIVE, RUN_TWO] }),
      'GET /api/workflow-approvals': () =>
        json({
          data: [
            APPROVAL,
            { ...APPROVAL, id: 'ap-2', run_id: 'run-two', created_at: RUN_TWO.created_at },
          ],
        }),
    })
    const line = await screen.findByRole('link', { name: /^1 more run needs you/ })
    expect(line).toHaveAttribute('href', `${PAGE}?tab=runs&run=run-two`)
    expect(line).not.toHaveTextContent('Waiting for you')
  })

  it('names the run it shows in the address, so a reload and the designer keep it', async () => {
    const rendered = renderAt(`${PAGE}?tab=runs`)
    await waitFor(() =>
      expect(rendered.router.state.location.search).toEqual({ tab: 'runs', run: 'run-live' }),
    )
  })

  it('shows the newest run instead of a run that does not exist, and does not remember it', async () => {
    const rendered = renderAt(`${PAGE}?tab=runs&run=run-gone`, {
      'GET /api/workflow-runs/run-gone': NOT_FOUND,
    })
    await waitFor(() =>
      expect(rendered.router.state.location.search).toEqual({ tab: 'runs', run: 'run-live' }),
    )
    expect(screen.queryByText('no such run')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Design' }))
    await userEvent.click(screen.getByRole('tab', { name: 'Runs' }))
    await waitFor(() =>
      expect(rendered.router.state.location.search).toEqual({ tab: 'runs', run: 'run-live' }),
    )
  })

  it('keeps the form start in the menu while a run is stopped from the header and a version waits', async () => {
    renderAt(`${PAGE}?tab=runs&run=run-live`, {
      [`GET /api/workflows/${WF_ID}`]: (req) =>
        json(
          new URL(req.url).searchParams.get('version') === '1'
            ? {
                ...VERSION_1,
                version: {
                  ...VERSION_1.version,
                  definition: { trigger: { form: { fields: [] } } },
                },
              }
            : SHOW,
        ),
      [`GET /api/workflows/${WF_ID}/form`]: () => json({ fields: [] }),
      [`GET /api/workflow-runs/${RUN_LIVE.id}`]: () => json(RUN_LIVE_DETAIL),
    })
    expect(await screen.findByRole('button', { name: 'Stop run' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /More actions for/ }))
    expect(await screen.findByRole('menuitem', { name: 'Start…' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Run now' })).toBeNull()
  })

  it('opens the run list from a list row', () => {
    const row = LIST[0]!
    const items = workflowMenu(row, {
      viewer: { id: 'someone', email: 's@example.com', isAdmin: false },
      busy: false,
      onRun: () => undefined,
      onPause: () => undefined,
      onResume: () => undefined,
    } as unknown as Parameters<typeof workflowMenu>[1])
    expect(items.find((item) => item.label === 'Open runs')).toMatchObject({
      href: `/workflows/${row.artifact_id}?tab=runs&all=1`,
    })
  })
})
