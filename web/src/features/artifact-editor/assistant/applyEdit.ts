import type { AnyExtension, Editor } from '@tiptap/core'
import { Node as PmNode } from '@tiptap/pm/model'
import { findRefusal } from '../guard'
import { candidateHolds, commit, withoutAutolinks, type ApplyResult } from '../transaction'
import { buildCandidate, type CandidateSource, type EditOperation } from './blockEdit'

export function blockParser(editor: Editor): CandidateSource['parse'] {
  return (markdown) => {
    const manager = editor.isDestroyed ? null : editor.markdown
    const text = markdown.replace(/\r\n/g, '\n')
    if (!manager || !text.trim() || findRefusal(text) !== null) return null
    try {
      const parsed = PmNode.fromJSON(
        editor.state.schema,
        withoutAutolinks(manager.parse(text), text, manager),
      )
      const nodes: PmNode[] = []
      parsed.forEach((node) => nodes.push(node))
      return nodes
    } catch {
      return null
    }
  }
}

export function applyEdit(
  editor: Editor,
  operations: EditOperation[],
  expected: PmNode,
  extensions: () => AnyExtension[],
): ApplyResult {
  if (editor.isDestroyed || !editor.isEditable) return 'refused'
  const { doc } = editor.state
  if (!doc.eq(expected)) return 'refused'
  try {
    const candidate = buildCandidate(doc, operations, { parse: blockParser(editor) })
    if (!candidate.ok) return 'refused'
    const tr = editor.state.tr.replaceWith(0, doc.content.size, candidate.doc.content)
    if (!tr.docChanged) return 'refused'
    tr.doc.check()
    if (!candidateHolds(tr.doc, extensions)) return 'refused'
    commit(editor, tr)
    return 'applied'
  } catch {
    return 'refused'
  }
}
