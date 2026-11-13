import { describe, expect, it } from 'vitest'
import { plainCommentImages, resolveCommentImages } from './commentImages'

const SHA = 'a'.repeat(64)

describe('comment image markers', () => {
  it('points an image marker at the thread image route and leaves plain links and code alone', () => {
    const source = `![chart](agnes-asset:${SHA}) [file](agnes-asset:${SHA}) \`agnes-asset:${SHA}\``
    expect(resolveCommentImages(source, 'art 1', 'pct_1')).toBe(
      `![chart](/api/artifacts/art%201/comments/pct_1/images/${SHA}) [file](agnes-asset:${SHA}) \`agnes-asset:${SHA}\``,
    )
  })

  it('shows an image as its alt text in a plain preview', () => {
    expect(
      plainCommentImages(`See ![my  chart](agnes-asset:${SHA}) and ![](agnes-asset:${SHA})`),
    ).toBe('See [image: my chart] and [image]')
  })
})
