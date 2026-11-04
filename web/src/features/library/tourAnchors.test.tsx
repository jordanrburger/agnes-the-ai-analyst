import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { TooltipProvider } from '@keboola/design'
import { render } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { PrimaryActionButton } from '../../patterns'
import { AgentsUseIt as ClassicAgentsUseIt } from '../library-classic/AgentsUseIt'
import { addMenu as classicAddMenu } from '../library-classic/addMenu'
import type { LibraryPage as ClassicLibraryPage } from '../library-classic/types'
import { addMenu } from './addMenu'
import { AgentsUseIt, CardAction } from './AgentsUseIt'
import { CatalogAction } from './catalog'
import { card, makeColumns, type ColumnContext } from './columns'
import { entry, SECTION } from './fixtures'
import type { LibraryPage } from './types'

const TOUR_JS = readFileSync(resolve(process.cwd(), '../app/web/static/js/tour.js'), 'utf8')

function selectorOf(key: string): string {
  const step = TOUR_JS.split(`key: '${key}',`)[1]?.split('\n    },')[0] ?? ''
  const selector = /selector: '([^']+)'/.exec(step)?.[1]
  if (!selector) throw new Error(`tour step ${key} has no selector`)
  return selector
}

const skill = (stack_state: string) =>
  entry(`s-${stack_state}`, { stack_state }, { section: { ...SECTION, key: 'skill' } })

const ctx = {
  onToggleAgents: vi.fn(),
  onDetails: vi.fn(),
  onShare: vi.fn(),
  onMakePrivate: vi.fn(),
  instanceName: 'Acme',
  fields: ['sharing'],
  detailsHref: () => '/library/x',
} as unknown as ColumnContext

const ADD_MENU = { add_menu: { upload: true, build: true, source: true } }

describe('welcome tour anchors on the React Library and Marketplace', () => {
  it('marks every "Add to my agents" control the in-stack step points at', () => {
    const inStack = selectorOf('in-stack')
    const off = skill('available')
    for (const control of [
      <CatalogAction entry={off} ctx={ctx} />,
      <AgentsUseIt entry={off} onToggle={vi.fn()} />,
      <CardAction entry={off} onToggle={vi.fn()} onDetails={vi.fn()} />,
      <ClassicAgentsUseIt entry={off} onToggle={vi.fn()} />,
    ]) {
      const { container, unmount } = render(<TooltipProvider>{control}</TooltipProvider>)
      expect(container.querySelector(inStack)).not.toBeNull()
      unmount()
    }
  })

  it('marks the Add button the add step points at', () => {
    const add = selectorOf('add')
    for (const action of [
      addMenu(ADD_MENU as unknown as LibraryPage, vi.fn()),
      classicAddMenu(ADD_MENU as unknown as ClassicLibraryPage, vi.fn()),
    ]) {
      if (!action) throw new Error('no Add action')
      const { container, unmount } = render(<PrimaryActionButton action={action} />)
      expect(container.querySelector(add)).not.toBeNull()
      unmount()
    }
  })

  it('marks the sharing control on a row and on a card for the share step', () => {
    const share = selectorOf('share')
    const mine = entry('mine', { ownership: 'mine', visibility_label: 'Private' })
    const sharing = makeColumns({ ...ctx, rows: [mine] }).find((column) => column.id === 'sharing')
    for (const node of [
      sharing?.cell(mine, new Set(['sharing'])),
      card(ctx)(mine, { actions: null, select: null, anySelected: false }),
    ]) {
      const { container, unmount } = render(<TooltipProvider>{node}</TooltipProvider>)
      expect(container.querySelector(share)).not.toBeNull()
      unmount()
    }
  })

  it('waits for anchors React renders after its fetch', () => {
    for (const key of ['in-stack', 'add', 'share']) {
      const step = TOUR_JS.split(`key: '${key}',`)[1]?.split('\n    },')[0] ?? ''
      expect(step).toContain('awaitAnchor: true')
    }
  })
})
