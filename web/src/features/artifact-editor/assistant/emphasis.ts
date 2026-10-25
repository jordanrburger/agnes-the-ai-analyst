export interface EmphasisSegment {
  text: string
  strong: boolean
  em: boolean
}

const MARKS =
  /\*\*\*(.+?)\*\*\*|\*\*(.+?)\*\*|(?<!\w)__(.+?)__(?!\w)|\*(.+?)\*|(?<!\w)_(.+?)_(?!\w)/s

function walk(text: string, strong: boolean, em: boolean, out: EmphasisSegment[]): void {
  let rest = text
  while (rest) {
    const found = MARKS.exec(rest)
    if (!found) {
      out.push({ text: rest, strong, em })
      return
    }
    if (found.index > 0) out.push({ text: rest.slice(0, found.index), strong, em })
    if (found[1] !== undefined) walk(found[1], true, true, out)
    else if (found[2] !== undefined || found[3] !== undefined)
      walk(found[2] ?? found[3] ?? '', true, em, out)
    else walk(found[4] ?? found[5] ?? '', strong, true, out)
    rest = rest.slice(found.index + found[0].length)
  }
}

export function parseEmphasis(text: string): EmphasisSegment[] {
  const out: EmphasisSegment[] = []
  walk(text, false, false, out)
  return out
}

export function emphasisNodes(text: string): Node[] {
  return parseEmphasis(text).map((segment) => {
    let node: Node = document.createTextNode(segment.text)
    if (segment.em) {
      const wrapper = document.createElement('em')
      wrapper.append(node)
      node = wrapper
    }
    if (segment.strong) {
      const wrapper = document.createElement('strong')
      wrapper.append(node)
      node = wrapper
    }
    return node
  })
}
