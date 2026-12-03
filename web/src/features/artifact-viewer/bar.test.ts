import { describe, expect, it, vi } from 'vitest'
import {
  editHref,
  editLabel,
  editToolShown,
  viewerGuestsEnabled,
  viewerMenu,
  type MenuHandlers,
} from './bar'
import type { ArtifactView } from './api'

const artifact = {
  id: 'a1',
  url: 'https://artifacts.example.com/p/a1',
  status: 'draft',
} as ArtifactView

const handlers = (over: Partial<MenuHandlers> = {}): MenuHandlers => ({
  narrow: false,
  brand: 'Agnes',
  copy: vi.fn(),
  watch: vi.fn(),
  settings: vi.fn(),
  rename: vi.fn(),
  rotate: vi.fn(),
  setPassword: vi.fn(),
  clearPassword: vi.fn(),
  trash: vi.fn(),
  purge: vi.fn(),
  ...over,
})

const labels = (items: ReturnType<typeof viewerMenu>) => items.map((i) => i.label)

describe('space menu item', () => {
  it('offers to make an editor’s artifact a space homepage', () => {
    const open = vi.fn()
    const items = viewerMenu(
      artifact,
      { level: 'manage' } as never,
      handlers({ space: { isSpace: false, open } }),
    )
    const item = items.find((i) => i.label === 'Use as space homepage…')
    item?.onSelect?.()
    expect(open).toHaveBeenCalled()
  })

  it('names the settings once the artifact is a space', () => {
    const items = viewerMenu(
      artifact,
      { level: 'owner' } as never,
      handlers({ space: { isSpace: true, open: vi.fn() } }),
    )
    expect(labels(items)).toContain('Space settings…')
  })

  it('stays out of the menu for readers and when spaces are off', () => {
    const spaceLabels = ['Space settings…', 'Use as space homepage…']
    for (const isSpace of [true, false]) {
      const reader = labels(
        viewerMenu(
          artifact,
          { level: 'read' } as never,
          handlers({ space: { isSpace, open: vi.fn() } }),
        ),
      )
      expect(reader.filter((l) => spaceLabels.includes(l))).toEqual([])
    }
    const off = labels(viewerMenu(artifact, { level: 'manage' } as never, handlers()))
    expect(off.filter((l) => spaceLabels.includes(l))).toEqual([])
  })
})

describe('offer ownership menu item', () => {
  it('opens the offer dialog for the owner', () => {
    const open = vi.fn()
    const items = viewerMenu(
      artifact,
      { level: 'owner' } as never,
      handlers({ offer: { open, review: vi.fn(), waiting: false } }),
    )
    const item = items.find((i) => i.label === 'Make owner…')
    item?.onSelect?.()
    expect(open).toHaveBeenCalled()
  })

  it('opens Settings › Ownership while an offer waits', () => {
    const open = vi.fn()
    const review = vi.fn()
    const items = viewerMenu(
      artifact,
      { level: 'owner' } as never,
      handlers({ offer: { open, review, waiting: true } }),
    )
    expect(labels(items)).not.toContain('Make owner…')
    const item = items.find((i) => i.label === 'Ownership offer waiting…')
    expect(item?.disabled).toBeFalsy()
    item?.onSelect?.()
    expect(review).toHaveBeenCalled()
    expect(open).not.toHaveBeenCalled()
  })

  it('stays out of the menu without a handler or in the trash', () => {
    const none = labels(viewerMenu(artifact, { level: 'owner' } as never, handlers()))
    expect(none).not.toContain('Make owner…')
    const trashed = labels(
      viewerMenu(
        { ...artifact, status: 'trashed' } as ArtifactView,
        { level: 'owner' } as never,
        handlers({ offer: { open: vi.fn(), review: vi.fn(), waiting: false } }),
      ),
    )
    expect(trashed).not.toContain('Make owner…')
  })
})

describe('edit entry for a Sheet', () => {
  it('opens the Sheet editor instead of the document editor', () => {
    const edit = { state: 'edit', route: 'sheet' } as Parameters<typeof editHref>[0]
    expect(editHref(edit, 'art-1')).toBe('/artifacts/sheet/art-1')
    expect(editLabel(edit, 'Agnes')).toBe('Edit sheet')
  })

  it('leaves a final Sheet to the reopen flow', () => {
    const edit = { state: 'final', route: 'sheet' } as Parameters<typeof editHref>[0]
    expect(editHref(edit, 'art-1')).toBeNull()
  })
})

describe('workbook download', () => {
  const sheet = { ...artifact, content_kind: 'sheet' } as ArtifactView
  const download = (items: ReturnType<typeof viewerMenu>) =>
    items
      .flatMap((i) => ('items' in i && i.items ? i.items : [i]))
      .find((i) => i.label === 'Download xlsx')

  it('offers the workbook of the version on screen', () => {
    expect(download(viewerMenu(sheet, null, handlers()))?.href).toBe(`${artifact.url}/sheet.xlsx`)
    expect(download(viewerMenu(sheet, null, handlers({ xlsxVersion: 2 })))?.href).toBe(
      `${artifact.url}/sheet.xlsx?v=2`,
    )
  })

  it('offers none for a document or when the author hid it', () => {
    expect(download(viewerMenu(artifact, null, handlers()))).toBeUndefined()
    const hidden = { ...sheet, reader_menu_hidden: ['xlsx'] } as ArtifactView
    expect(download(viewerMenu(hidden, null, handlers()))).toBeUndefined()
  })
})

describe('reader menu parity', () => {
  const hidden = {
    ...artifact,
    reader_menu_hidden: ['copy_link', 'chat', 'about'],
  } as ArtifactView
  const shown = 'https://artifacts.example.com/p/a1/pages/ap_1/v/3'
  const on = () =>
    handlers({ shownUrl: shown, printUrl: `${shown}?reader=once`, chatHref: '/chat?artifact=a1' })

  it('copies the Page shown at its latest version, prints the version shown once and links About to the old target', () => {
    const menu = on()
    const items = viewerMenu(artifact, { level: 'read' } as never, menu)
    items.find((i) => i.label === 'Copy link')?.onSelect?.()
    expect(menu.copy).toHaveBeenCalledWith('https://artifacts.example.com/p/a1/pages/ap_1', 'Link')
    expect(items.find((i) => i.label === 'Print…')?.href).toBe(`${shown}?reader=once`)
    expect(items.find((i) => i.label === 'Open in Agnes chat')?.href).toBe('/chat?artifact=a1')
    expect(items.find((i) => i.label === 'About artifacts')?.href).toBe(
      'https://artifacts.example.com/llms.txt',
    )
  })

  it('hides Copy link, chat and About from a Reader when the author hid them, never from a Manager', () => {
    const names = ['Copy link', 'Open in Agnes chat', 'About artifacts']
    const reader = labels(viewerMenu(hidden, { level: 'read' } as never, on()))
    expect(reader.filter((l) => names.includes(l))).toEqual([])
    const manager = labels(viewerMenu(hidden, { level: 'manage' } as never, on()))
    expect(manager.filter((l) => names.includes(l))).toEqual(names)
  })
})

describe('copying the artifact link', () => {
  const readable = {
    ...artifact,
    title: 'Q2 report',
    share_url: 'https://agnes.example.com/a/brisk-otter-lunar-plaza',
  } as ArtifactView

  it('copies the readable link with the title as one Copy link', () => {
    const menu = handlers({ shownUrl: `${artifact.url}/` })
    const items = viewerMenu(readable, { level: 'read' } as never, menu)
    items.find((i) => i.label === 'Copy link')?.onSelect?.()
    expect(menu.copy).toHaveBeenCalledWith(readable.share_url, 'Link', 'Q2 report')
  })

  it('copies the link to the latest version while an older version is shown', () => {
    const menu = handlers({ shownUrl: `${artifact.url}/v/2` })
    const items = viewerMenu(readable, { level: 'read' } as never, menu)
    items.find((i) => i.label === 'Copy link')?.onSelect?.()
    expect(menu.copy).toHaveBeenCalledWith(readable.share_url, 'Link', 'Q2 report')
  })

  it('offers the link to the older version shown as its own item', () => {
    const pinned = `${artifact.url}/v/2`
    const menu = handlers({ shownUrl: pinned, versionLink: { number: 2, href: pinned } })
    const items = viewerMenu(readable, { level: 'read' } as never, menu)
    items.find((i) => i.label === 'Copy link to v2')?.onSelect?.()
    expect(menu.copy).toHaveBeenCalledWith(pinned, 'Link to v2')
    expect(labels(viewerMenu(readable, { level: 'read' } as never, handlers()))).not.toContain(
      'Copy link to v2',
    )
  })

  it('keeps the reader link of a Page, without a title', () => {
    const shown = `${artifact.url}/pages/ap_1`
    const menu = handlers({ shownUrl: `${shown}/v/4` })
    const items = viewerMenu(readable, { level: 'read' } as never, menu)
    items.find((i) => i.label === 'Copy link')?.onSelect?.()
    expect(menu.copy).toHaveBeenCalledWith(shown, 'Link')
  })

  it('falls back to the reader link before the first published version', () => {
    const menu = handlers()
    const items = viewerMenu({ ...artifact, title: 'Draft' } as ArtifactView, null, menu)
    items.find((i) => i.label === 'Copy link')?.onSelect?.()
    expect(menu.copy).toHaveBeenCalledWith(artifact.url, 'Link', 'Draft')
  })
})

describe('guests in the Share dialog', () => {
  it('offers guests only to an Editor or above while guests are on and the artifact is not in the trash', () => {
    const on = { guests_enabled: true }
    expect(viewerGuestsEnabled(on, 'manage', false)).toBe(true)
    expect(viewerGuestsEnabled(on, 'owner', false)).toBe(true)
    expect(viewerGuestsEnabled(on, 'read', false)).toBe(false)
    expect(viewerGuestsEnabled(on, 'contribute', false)).toBe(false)
    expect(viewerGuestsEnabled(on, 'manage', true)).toBe(false)
    expect(viewerGuestsEnabled({ guests_enabled: false }, 'manage', false)).toBe(false)
    expect(viewerGuestsEnabled(undefined, 'manage', false)).toBe(false)
  })
})

describe('edit entry beside the Agnes panel', () => {
  const edit = (route: 'agnes' | 'editor' | 'sheet') => ({ state: 'edit', route }) as never

  it('hides Edit when it would only open the Agnes panel a second time', () => {
    expect(editToolShown(edit('agnes'), true)).toBe(false)
    expect(editToolShown(edit('agnes'), false)).toBe(true)
  })

  it('keeps Edit for the editor and the sheet', () => {
    expect(editToolShown(edit('editor'), true)).toBe(true)
    expect(editToolShown(edit('sheet'), true)).toBe(true)
  })
})
