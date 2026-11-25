import { Extension, type Editor } from '@tiptap/core'
import type { Node as PmNode } from '@tiptap/pm/model'
import { Plugin, PluginKey } from '@tiptap/pm/state'
import { Decoration, DecorationSet } from '@tiptap/pm/view'
import type { DraftPage, PageItem } from './api'

const PAGE_LINK = /^agnes-page:(home|ap_[0-9a-f]{32})$/

export const PAGE_LINK_REFRESH = 'pageLinkTargets'

export interface LinkTarget {
  id: string
  title: string
}

export function pageLinkId(href: string | null | undefined): string | null {
  return PAGE_LINK.exec(href ?? '')?.[1] ?? null
}

export function pageHref(id: string): string {
  return `agnes-page:${id}`
}

export function isPageHref(href: string | null | undefined): boolean {
  return (href ?? '').toLowerCase().startsWith('agnes-page:')
}

export function linkTargets(input: {
  pages: readonly PageItem[] | undefined
  drafts: readonly DraftPage[] | undefined
  current: { id: string; title: string }
}): LinkTarget[] {
  const seen = new Set<string>(['home'])
  const targets: LinkTarget[] = [{ id: 'home', title: 'Homepage' }]
  const add = (id: string, title: string) => {
    if (!pageLinkId(pageHref(id)) || seen.has(id)) return
    seen.add(id)
    targets.push({ id, title: title.trim() || 'Untitled page' })
  }
  for (const page of [...(input.pages ?? [])]
    .filter((page) => !page.trashed_at)
    .sort((a, b) => a.position - b.position)) {
    add(page.id, page.title)
  }
  for (const draft of [...(input.drafts ?? [])].sort((a, b) => a.position - b.position)) {
    add(draft.planned_page_id, draft.id === input.current.id ? input.current.title : draft.title)
  }
  return targets
}

function titleIndex(targets: readonly LinkTarget[]): Map<string, string> {
  return new Map(targets.map((target) => [target.id, target.title]))
}

function describeIn(href: string | null | undefined, titles: ReadonlyMap<string, string>) {
  if (!isPageHref(href)) return null
  const id = pageLinkId(href)
  const title = id ? titles.get(id) : undefined
  return title === undefined ? 'Page not found' : `Link to page: ${title}`
}

export function describeLink(
  href: string | null | undefined,
  targets: readonly LinkTarget[],
): string | null {
  return describeIn(href, titleIndex(targets))
}

function build(doc: PmNode, titles: ReadonlyMap<string, string>): DecorationSet {
  const found: Decoration[] = []
  doc.descendants((node, pos) => {
    if (!node.isText) return
    for (const mark of node.marks) {
      if (mark.type.name !== 'link') continue
      const title = describeIn(mark.attrs.href as string, titles)
      if (title) found.push(Decoration.inline(pos, pos + node.nodeSize, { title }))
    }
  })
  return DecorationSet.create(doc, found)
}

export function pageLinkTitles(getTargets: () => readonly LinkTarget[]) {
  const key = new PluginKey<DecorationSet>('pageLinkTitles')
  return Extension.create({
    name: 'pageLinkTitles',
    addProseMirrorPlugins() {
      return [
        new Plugin<DecorationSet>({
          key,
          state: {
            init: (_, state) => build(state.doc, titleIndex(getTargets())),
            apply: (tr, old) =>
              tr.docChanged || tr.getMeta(PAGE_LINK_REFRESH) !== undefined
                ? build(tr.doc, titleIndex(getTargets()))
                : old.map(tr.mapping, tr.doc),
          },
          props: {
            decorations: (state) => key.getState(state),
          },
        }),
      ]
    },
  })
}

export function applyLink(editor: Editor, href: string, label?: string, embed?: boolean): void {
  const attrs = embed === undefined ? { href } : { href, embed }
  const chain = editor.chain().focus()
  if (label && editor.state.selection.empty && !editor.isActive('link')) {
    chain.insertContent({ type: 'text', text: label, marks: [{ type: 'link', attrs }] }).run()
  } else {
    chain.extendMarkRange('link').setLink(attrs).run()
  }
}
