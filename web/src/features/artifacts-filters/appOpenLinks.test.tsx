import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { DataAppRow } from '../data-apps-index/types'
import { appOpenHref, appToRow } from './appRows'
import { ArtifactCard, type RowContext } from './columns'

const noop = () => undefined

function app(over: Partial<DataAppRow> = {}): DataAppRow {
  return {
    id: 'app_1',
    slug: 'cfo-daily-os',
    name: 'CFO Daily OS',
    effective_description: 'Statements and signals for the finance team',
    owner_user_id: 'roman',
    owner_email: 'roman@example.com',
    owner_name: 'Roman Novák',
    kind: 'hosted',
    state: 'running',
    reachable: true,
    url: 'https://cfo-daily-os.apps.example.com/',
    created_at: '2026-11-20T10:00:00Z',
    updated_at: '2026-11-26T09:00:00Z',
    ...over,
  } as DataAppRow
}

function ctx(inAgnes: boolean): RowContext {
  return {
    me: 'roman',
    checked: new Set(),
    onCheck: noop,
    detailsHref: (row) => `/apps/detail/${row.app?.slug}`,
    appOpenHref: (row) => (row.app ? appOpenHref(row.app, inAgnes) : null),
    onWatch: noop,
    onCopyLink: noop,
    onSetStatus: noop,
    onTrash: noop,
    onRestore: noop,
  }
}

function titleHref(data: DataAppRow, inAgnes: boolean) {
  render(
    <TooltipProvider>
      <ArtifactCard row={appToRow(data)} ctx={ctx(inAgnes)} />
    </TooltipProvider>,
  )
  return screen.getByRole('link', { name: /CFO Daily OS/ })
}

describe('appOpenHref', () => {
  it('opens hosted apps inside Agnes when the viewer is on', () => {
    expect(appOpenHref(app(), true)).toBe('/apps/view/cfo-daily-os')
  })

  it('leaves linked apps, drafts and the switched-off case to the old behaviour', () => {
    expect(appOpenHref(app({ kind: 'linked' }), true)).toBeNull()
    expect(appOpenHref({ ...app(), is_draft: true }, true)).toBeNull()
    expect(appOpenHref(app(), false)).toBeNull()
  })
})

describe('app card link', () => {
  it('opens a running app inside Agnes instead of a new tab', () => {
    const link = titleHref(app(), true)
    expect(link).toHaveAttribute('href', '/apps/view/cfo-daily-os')
    expect(link).not.toHaveAttribute('target', '_blank')
  })

  it('still opens a running app on its own address when the viewer is off', () => {
    const link = titleHref(app(), false)
    expect(link).toHaveAttribute('href', 'https://cfo-daily-os.apps.example.com/')
    expect(link).toHaveAttribute('target', '_blank')
  })

  it('opens a stopped app inside Agnes too, where it explains what to do', () => {
    expect(titleHref(app({ state: 'stopped', reachable: false }), true)).toHaveAttribute(
      'href',
      '/apps/view/cfo-daily-os',
    )
  })
})

describe('same-origin apps', () => {
  const sameOrigin = { url: '/apps/cfo-daily-os/', reachable: true }

  it('open at their own address for a teammate, since the viewer frames them only for the owner', () => {
    expect(appOpenHref(app({ ...sameOrigin, my_role: 'viewer' }), true)).toBeNull()
  })

  it('still open inside Agnes for the owner', () => {
    expect(appOpenHref(app({ ...sameOrigin, my_role: 'owner' }), true)).toBe(
      '/apps/view/cfo-daily-os',
    )
  })

  it('still open inside Agnes when not reachable, so the viewer can explain why', () => {
    expect(appOpenHref(app({ ...sameOrigin, reachable: false, my_role: 'viewer' }), true)).toBe(
      '/apps/view/cfo-daily-os',
    )
  })

  it('leave apps on their own origin inside Agnes for everyone', () => {
    expect(appOpenHref(app({ my_role: 'viewer' }), true)).toBe('/apps/view/cfo-daily-os')
  })
})
