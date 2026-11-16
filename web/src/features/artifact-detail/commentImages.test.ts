import { describe, expect, it } from 'vitest'
import { hasCommentImages, plainCommentImages, resolveCommentImages } from './commentImages'

const SHA = 'a'.repeat(64)

describe('comment image markers', () => {
  it('points an image marker at the thread image route and leaves plain links and code alone', () => {
    const source = `![chart](agnes-asset:${SHA}) [file](agnes-asset:${SHA}) \`agnes-asset:${SHA}\``
    expect(resolveCommentImages(source, 'art 1', 'pct_1')).toBe(
      `![chart](/api/artifacts/art%201/comments/pct_1/images/${SHA}) [file](agnes-asset:${SHA}) \`agnes-asset:${SHA}\``,
    )
  })

  it('leaves a marker inside a code span or a fenced block as literal text', () => {
    const source = `\`![a](agnes-asset:${SHA})\`\n\n\`\`\`\n![b](agnes-asset:${SHA})\n\`\`\`\n`
    expect(resolveCommentImages(source, 'art', 'pct_1')).toBe(source)
    expect(plainCommentImages(source)).toBe(source)
    expect(hasCommentImages(source)).toBe(false)
  })

  it('does not let stray backticks in other paragraphs hide an image', () => {
    const source = `one \` tick\n\n![a](agnes-asset:${SHA})\n\nanother \` tick`
    expect(hasCommentImages(source)).toBe(true)
    expect(plainCommentImages(source)).toBe('one ` tick\n\n[image: a]\n\nanother ` tick')
    expect(resolveCommentImages(source, 'art', 'pct_1')).toContain(
      `![a](/api/artifacts/art/comments/pct_1/images/${SHA})`,
    )
  })

  it('rewrites a linked image and keeps a quoted title for the Markdown parser', () => {
    const url = `/api/artifacts/art/comments/pct_1/images/${SHA}`
    expect(
      resolveCommentImages(`[![shot](agnes-asset:${SHA})](https://example.com)`, 'art', 'pct_1'),
    ).toBe(`[![shot](${url})](https://example.com)`)
    expect(resolveCommentImages(`![shot](agnes-asset:${SHA} 'Screenshot')`, 'art', 'pct_1')).toBe(
      `![shot](${url} 'Screenshot')`,
    )
  })

  it('leaves an escaped image marker as text', () => {
    const source = `\\![x](agnes-asset:${SHA})`
    expect(resolveCommentImages(source, 'art', 'pct_1')).toBe(source)
    expect(hasCommentImages(source)).toBe(false)
    expect(plainCommentImages(source)).toBe(source)
  })

  it('shows an image as its alt text in a plain preview', () => {
    expect(
      plainCommentImages(`See ![my  chart](agnes-asset:${SHA}) and ![](agnes-asset:${SHA})`),
    ).toBe('See [image: my chart] and [image]')
  })
})
