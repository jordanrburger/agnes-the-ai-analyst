import { describe, expect, it } from 'vitest'
import { workflowHref } from './columns'
import { rowAbilities } from './listCards'
import { LIST } from './testing/fixtures'

const OWNER = { id: LIST[0]!.owner_user_id ?? null }
const active = { ...LIST[0]!, trigger_kind: 'manual' as const }

describe('rowAbilities', () => {
  it('offers Run now and Pause to the owner of an active workflow, as the workflow page does', () => {
    expect(rowAbilities(active, OWNER)).toEqual({
      run: true,
      form: false,
      pause: true,
      resume: false,
    })
    expect(rowAbilities({ ...active, trigger_kind: 'form' }, OWNER).form).toBe(true)
    expect(rowAbilities({ ...active, needs_reactivation: true }, OWNER).run).toBe(false)
  })

  it('lets a deputy pause but not run, and offers nothing to anyone else', () => {
    const someone = { id: 'u-someone' }
    expect(rowAbilities({ ...active, viewer_is_deputy: true }, someone)).toEqual({
      run: false,
      form: false,
      pause: true,
      resume: false,
    })
    expect(rowAbilities(active, someone)).toEqual({
      run: false,
      form: false,
      pause: false,
      resume: false,
    })
  })

  it('offers Resume on a paused workflow the way the page does', () => {
    const paused = { ...active, paused_reason: 'owner_request' }
    const deputy = { id: 'u-someone' }
    expect(rowAbilities(paused, OWNER).resume).toBe(true)
    expect(rowAbilities({ ...paused, viewer_is_deputy: true }, deputy).resume).toBe(true)
    const byAdmin = { ...paused, paused_reason: 'admin_request', viewer_is_deputy: true }
    expect(rowAbilities(byAdmin, deputy).resume).toBe(false)
  })
})

describe('workflowHref', () => {
  const open_live_run = { id: 'run-9' } as NonNullable<typeof active.open_live_run>
  const running = { ...active, open_live_run, preview: null, steps: [] }

  it('opens the diagram with the run for a viewer who sees the definition', () => {
    expect(workflowHref(running)).toContain('tab=diagram&run=run-9')
  })

  it('opens the Runs tab with the run selected for a deputy without definition access', () => {
    expect(workflowHref({ ...running, viewer_is_deputy: true })).toContain('tab=runs&run=run-9')
  })
})
