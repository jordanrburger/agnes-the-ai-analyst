import type { Editor } from '@tiptap/core'
import { useEffect, useRef, useState } from 'react'
import { CommandMenu, nextCommand, useNarrow, type CommandMenuItem } from '../../patterns'
import { BLOCK_ICON, TABLE_ICON } from './blockIcons'
import {
  IN_HEADING,
  IN_TABLE,
  NESTED,
  NUMBERING_BLOCKED,
  blocks,
  isNested,
  matchBlocks,
  matchTableActions,
} from './blocks'
import type { EditorMode } from './frontMatter'
import { blocksNumbering } from './mathNodes'
import { openedByPlus, slashMatch, type SlashMatch, type SlashStorage } from './slashMenu'

const MENU_ID = 'editor-slash-menu'

function anchorAt(editor: Editor, pos: number) {
  try {
    return editor.view.coordsAtPos(pos)
  } catch {
    const box = editor.view.dom.getBoundingClientRect()
    return { left: box.left, top: box.top, bottom: box.top }
  }
}

function useSlash(editor: Editor): SlashMatch | null {
  const [match, setMatch] = useState<SlashMatch | null>(() => slashMatch(editor.state))
  useEffect(() => {
    const read = () => {
      const next = slashMatch(editor.state)
      setMatch((prev) =>
        prev?.from === next?.from && prev?.to === next?.to && prev?.query === next?.query
          ? prev
          : next,
      )
    }
    const hide = () => setMatch(null)
    editor.on('transaction', read)
    editor.on('focus', read)
    editor.on('blur', hide)
    return () => {
      editor.off('transaction', read)
      editor.off('focus', read)
      editor.off('blur', hide)
    }
  }, [editor])
  return match
}

function menuFor(
  editor: Editor,
  match: SlashMatch | null,
  mode: EditorMode,
  lockedReason: string | undefined,
  active: string | null,
  media: boolean,
) {
  const nested = match ? isNested(editor) : false
  const inTable = match ? editor.isActive('table') : false
  const inHeading = match ? editor.isActive('heading') : false
  const numbering =
    match !== null &&
    blocksNumbering(editor.state.doc, editor.state.selection.from, editor.state.selection.to)
  const shown = match ? matchBlocks(blocks(mode, { media }), match.query) : []
  const tableShown = inTable && match ? matchTableActions(match.query) : []
  const items: CommandMenuItem[] = [
    ...tableShown.map((action) => ({
      id: `table:${action.id}`,
      label: action.label,
      group: 'Table',
      icon: TABLE_ICON[action.id],
      disabledReason: lockedReason,
    })),
    ...shown.map((block) => ({
      id: block.id,
      label: block.label,
      group: block.group,
      icon: BLOCK_ICON[block.id],
      hint: block.shortcut,
      disabledReason:
        lockedReason ??
        (block.nestedReason && nested
          ? NESTED
          : block.tableReason && inTable
            ? IN_TABLE
            : block.headingReason && inHeading
              ? IN_HEADING
              : block.id === 'ordered' && numbering
                ? NUMBERING_BLOCKED
                : undefined),
    })),
  ]
  const firstOpen = items.find((item) => !item.disabledReason)?.id ?? null
  const current = items.some((item) => item.id === active && !item.disabledReason)
    ? active
    : firstOpen
  return { shown, tableShown, items, current }
}

export function SlashCommands({
  editor,
  mode,
  lockedReason,
  media = false,
  onImage,
  onFormula,
}: {
  editor: Editor
  mode: EditorMode
  lockedReason?: string
  media?: boolean
  onImage: () => void
  onFormula: (kind: 'inline' | 'block') => void
}) {
  const match = useSlash(editor)
  const phone = useNarrow('(max-width: 767px)')
  const [, setScrolled] = useState(0)
  useEffect(() => {
    if (!match) return
    const follow = () => setScrolled((n) => n + 1)
    window.addEventListener('scroll', follow, true)
    window.addEventListener('resize', follow)
    return () => {
      window.removeEventListener('scroll', follow, true)
      window.removeEventListener('resize', follow)
    }
  }, [match])
  const [active, setActive] = useState<string | null>(null)
  const openedAt = match?.from ?? null
  const [seenAt, setSeenAt] = useState<number | null>(openedAt)
  if (openedAt !== seenAt) {
    setSeenAt(openedAt)
    setActive(null)
  }
  const { items, current } = menuFor(editor, match, mode, lockedReason, active, media)

  const latest = useRef({ mode, lockedReason, active, onImage, onFormula, seenAt, media })
  latest.current = { mode, lockedReason, active, onImage, onFormula, seenAt, media }

  const pick = (id: string) => {
    const now = slashMatch(editor.state)
    if (!now) return
    const {
      shown,
      tableShown,
      items: list,
    } = menuFor(
      editor,
      now,
      latest.current.mode,
      latest.current.lockedReason,
      null,
      latest.current.media,
    )
    if (list.find((i) => i.id === id)?.disabledReason) return
    const action = tableShown.find((a) => `table:${a.id}` === id)
    const block = shown.find((b) => b.id === id)
    if (!action && !block) return
    const chain = editor.chain().focus().deleteRange({ from: now.from, to: now.to })
    if (action) {
      action.apply(chain).run()
      return
    }
    if (!block) return
    if (block.id === 'image') {
      chain.run()
      latest.current.onImage()
      return
    }
    if (block.id === 'formulaInline' || block.id === 'formulaBlock') {
      chain.run()
      latest.current.onFormula(block.id === 'formulaBlock' ? 'block' : 'inline')
      return
    }
    block.apply?.(chain).run()
  }
  const pickRef = useRef(pick)
  pickRef.current = pick

  useEffect(() => {
    const storage = (editor.storage as unknown as { slashMenu?: SlashStorage }).slashMenu
    if (!storage) return
    storage.onKey = (key) => {
      const { mode: m, lockedReason: locked, active, seenAt: at, media: md } = latest.current
      const now = slashMatch(editor.state)
      const fresh = menuFor(editor, now, m, locked, now?.from === at ? active : null, md)
      if (key === 'ArrowDown' || key === 'ArrowUp') {
        const next = nextCommand(fresh.items, fresh.current, key === 'ArrowDown' ? 1 : -1)
        latest.current.active = next
        latest.current.seenAt = now?.from ?? null
        setActive(next)
        return true
      }
      if (key === 'Enter' || key === 'Tab') {
        if (!fresh.current) return false
        const chosen = now?.from === at && active !== null
        if (now?.query === '' && !chosen && !openedByPlus(editor.state)) return false
        pickRef.current(fresh.current)
        return true
      }
      return false
    }
    return () => {
      storage.onKey = null
    }
  }, [editor])

  if (!match || editor.isDestroyed) return null
  const coords = anchorAt(editor, match.from)
  return (
    <CommandMenu
      id={MENU_ID}
      owner={editor.view.dom}
      label="Insert a block"
      items={items}
      active={current}
      onActive={setActive}
      onPick={pick}
      anchor={{ left: coords.left, top: coords.top, bottom: coords.bottom }}
      emptyText={
        phone
          ? `Nothing called “${match.query}”.`
          : `Nothing called “${match.query}”. Keep typing, or press Esc.`
      }
      footer={
        phone ? undefined : (
          <>
            <span>↑↓ to move</span>
            <span>↵ to insert</span>
            <span>Esc to close</span>
          </>
        )
      }
    />
  )
}
