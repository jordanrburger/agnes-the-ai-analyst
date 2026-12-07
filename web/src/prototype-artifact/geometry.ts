const STAGE_ID = 'agnes-prototype-stage'

const nativeRect = Element.prototype.getBoundingClientRect

interface Frame {
  left: number
  top: number
  scale: number
}

const IDENTITY: Frame = { left: 0, top: 0, scale: 1 }

const stageElement = () => document.getElementById(STAGE_ID)

export const realRect = (element: Element) => nativeRect.call(element)

const frameOf = (stage: HTMLElement): Frame => {
  const box = nativeRect.call(stage)
  const scale = stage.offsetWidth ? box.width / stage.offsetWidth : 1
  return { left: box.left, top: box.top, scale: scale || 1 }
}

const frameFor = (node: unknown): Frame => {
  const stage = stageElement()
  if (!stage || !(node instanceof Node) || node === stage || !stage.contains(node)) return IDENTITY
  return frameOf(stage)
}

const plain = (frame: Frame) => frame.scale === 1 && frame.left === 0 && frame.top === 0

const toStage = (box: DOMRectReadOnly, frame: Frame) =>
  new DOMRect(
    (box.left - frame.left) / frame.scale,
    (box.top - frame.top) / frame.scale,
    box.width / frame.scale,
    box.height / frame.scale,
  )

const patchRects = () => {
  Element.prototype.getBoundingClientRect = function stageRect(this: Element) {
    const box = nativeRect.call(this)
    const frame = frameFor(this)
    return plain(frame) ? box : toStage(box, frame)
  }
}

const patchPointer = () => {
  for (const [axis, offset] of [
    ['clientX', 'left'],
    ['clientY', 'top'],
    ['x', 'left'],
    ['y', 'top'],
  ] as const) {
    const native = Object.getOwnPropertyDescriptor(MouseEvent.prototype, axis)
    if (!native?.get) continue
    const read = native.get
    Object.defineProperty(MouseEvent.prototype, axis, {
      configurable: true,
      get(this: MouseEvent) {
        const value = Number(read.call(this))
        const frame = frameFor(this.target)
        return plain(frame) ? value : (value - frame[offset]) / frame.scale
      },
    })
  }
}

export const installStageGeometry = () => {
  patchRects()
  patchPointer()
}
