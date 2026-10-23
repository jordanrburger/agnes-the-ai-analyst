import { describe, expect, it } from 'vitest'
import cases from '../../../../tests/fixtures/artifact_editor_editability.json'
import { prepare } from './document'
import { REFUSAL_ENTITY, REFUSAL_FOOTNOTE, REFUSAL_HTML } from './guard'

const REASONS: Record<string, string> = {
  html: REFUSAL_HTML,
  entity: REFUSAL_ENTITY,
  footnote: REFUSAL_FOOTNOTE,
}

describe('editor editability shared with the server', () => {
  it.each(cases)('$name', ({ markdown, editable, reason }) => {
    const refusal = prepare(markdown).refusal
    expect(refusal === null).toBe(editable)
    expect(refusal).toBe(reason === null ? null : REASONS[reason])
  })
})
