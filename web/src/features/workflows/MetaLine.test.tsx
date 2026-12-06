import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { MetaLine, metaParts } from './pageMeta'
import type { WorkflowShow } from './types'

const SHOW = {
  artifact_id: 'a',
  owner_user_id: 'owner',
  owner_name: 'Dana Novak',
  owner_email: 'dana@example.com',
  versions: [{ version_number: 8 }],
  active_version: 7,
  version: {
    version_number: 8,
    definition: { workflow: 'w', trigger: { schedule: '0 7 * * 1' }, do: [] },
  },
} as unknown as WorkflowShow

describe('the header subtitle', () => {
  it('says the version fact as its own sentence', () => {
    const parts = metaParts({
      show: SHOW,
      viewer: { id: 'owner', email: null, isAdmin: false },
      state: { kind: 'active', tone: 'ready', label: 'Active' },
      schedule: null,
    })
    const text = renderToStaticMarkup(<MetaLine parts={parts} />)
    expect(text).toMatch(/\. Version 8 is saved, not active\.$/)
    expect(text).not.toMatch(/ and version/i)
  })

  it('names who can activate a never-run draft owned by someone else', () => {
    const draft = { ...SHOW, active_version: null } as WorkflowShow
    const parts = metaParts({
      show: draft,
      viewer: { id: 'admin', email: null, isAdmin: true },
      state: { kind: 'draft', tone: 'draft', label: 'Draft' },
      schedule: null,
    })
    expect(renderToStaticMarkup(<MetaLine parts={parts} />)).toContain(
      'Only Dana Novak can activate it.',
    )
  })
})
