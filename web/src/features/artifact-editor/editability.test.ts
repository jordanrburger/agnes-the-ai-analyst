import { describe, expect, it } from 'vitest'
import cases from '../../../../tests/fixtures/artifact_editor_editability.json'
import { prepare } from './document'
import { REFUSAL_ENTITY, REFUSAL_FOOTNOTE, REFUSAL_HTML, REFUSAL_SIZE } from './guard'

const REASONS: Record<string, string> = {
  html: REFUSAL_HTML,
  entity: REFUSAL_ENTITY,
  footnote: REFUSAL_FOOTNOTE,
  size: REFUSAL_SIZE,
}

describe('editor editability shared with the server', () => {
  it.each(cases)('$name', (entry) => {
    const { editable, reason } = entry
    const repeat = (entry as { repeat?: [string, number] }).repeat
    const markdown = repeat ? entry.markdown + repeat[0].repeat(repeat[1]) : entry.markdown
    const refusal = prepare(markdown).refusal
    expect(refusal === null).toBe(editable)
    expect(refusal).toBe(reason === null ? null : REASONS[reason])
  })
})
