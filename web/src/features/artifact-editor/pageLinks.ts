import { Extension } from '@tiptap/core'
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

export function describeLink(
  href: string | null | undefined,
  targets: readonly LinkTarget[],
): string | null {
  if (!isPageHref(href)) return null
  const id = pageLinkId(href)
  const found = id ? targets.find((target) => target.id === id) : undefined
  return found ? `Link to page: ${found.title}` : 'Page not found'
}

export function pageLinkTitles(getTargets: () => readonly LinkTarget[]) {
  return Extension.create({
    name: 'pageLinkTitles',
    addProseMirrorPlugins() {
      return [
        new Plugin({
          key: new PluginKey('pageLinkTitles'),
          props: {
            decorations(state) {
              const targets = getTargets()
              const found: Decoration[] = []
              state.doc.descendants((node, pos) => {
                if (!node.isText) return
                for (const mark of node.marks) {
                  if (mark.type.name !== 'link') continue
                  const title = describeLink(mark.attrs.href as string, targets)
                  if (title) found.push(Decoration.inline(pos, pos + node.nodeSize, { title }))
                }
              })
              return DecorationSet.create(state.doc, found)
            },
          },
        }),
      ]
    },
  })
}
