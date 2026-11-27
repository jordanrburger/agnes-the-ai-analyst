import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { READINESS_RED, WF_ID } from './testing/fixtures'
import { json, renderAt, stubFetch } from './testing/harness'
import type { DesignerRequest } from './WorkflowDesigner'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

vi.mock('./WorkflowDesigner', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./WorkflowDesigner')>()
  return {
    ...actual,
    WorkflowDesigner: ({
      request,
      children,
    }: {
      request: DesignerRequest | null
      children: ReactNode
    }) => (
      <>
        {request ? (
          <output data-testid="designer-request" data-send={String(request.send === true)}>
            {request.text}
          </output>
        ) : null}
        {children}
      </>
    ),
  }
})

stubFetch()

const BLOCKED = {
  ...READINESS_RED,
  blocking_count: 1,
  readiness_state: 'needs_attention',
  checks: [
    ...READINESS_RED.checks,
    {
      code: 'step_invalid',
      status: 'red',
      kind: 'local',
      message: 'Step notify names no channel',
      path: '',
      subject: null,
      fix_url: '',
      fix_text: 'Name the channel.',
      fix_in_definition: true,
    },
  ],
}

describe('Fix this in the activation dialog', () => {
  it('closes the dialog and sends the fix to the designer', async () => {
    renderAt(`/workflows/${WF_ID}?activate=2`, {
      [`GET /api/workflows/${WF_ID}/readiness`]: () => json(BLOCKED),
    })
    const dialog = await screen.findByRole('dialog', { name: 'Activate version 2?' })
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Fix this' }))
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Activate version 2?' })).toBeNull(),
    )
    const request = screen.getByTestId('designer-request')
    expect(request).toHaveAttribute('data-send', 'true')
    expect(request).toHaveTextContent('Step notify names no channel')
  })
})
