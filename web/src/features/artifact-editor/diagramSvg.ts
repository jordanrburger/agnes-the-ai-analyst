export const SVG_NS = 'http://www.w3.org/2000/svg'
export const MAX_BYTES = 60_000
export const MAX_ELEMENTS = 1500
export const MAX_DEPTH = 12
export const MAX_PATH_BYTES = 8192
export const MAX_ROOT_SIZE = 4000
export const MAX_COORDINATE = 100000
export const MAX_CAPTION_CHARS = 200
export const MAX_TEXT_CHARS = 500

const ELEMENTS: ReadonlySet<string> = new Set([
  'svg',
  'g',
  'defs',
  'title',
  'desc',
  'path',
  'rect',
  'circle',
  'ellipse',
  'line',
  'polyline',
  'polygon',
  'text',
  'tspan',
  'marker',
])
const TEXT_ELEMENTS: ReadonlySet<string> = new Set(['text', 'tspan'])
const PLAIN_TEXT_ELEMENTS: ReadonlySet<string> = new Set(['title', 'desc'])

const S = '[ \\t\\n\\r\\f\\v]'
const NUM = '[-+]?(?:[0-9]+(?:\\.[0-9]+)?|\\.[0-9]+)'
const NUMBER = new RegExp(`^${NUM}$`)
const ID_PATTERN = '[A-Za-z][A-Za-z0-9_-]'
const MODEL_ID_CHARS = 30
const STORED_ID_CHARS = 40
const HEX = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/
const FONT_FAMILY = /^[A-Za-z0-9 ,'"-]{1,100}$/
const FONT_SIZE = new RegExp(`^(${NUM})(?:px)?$`)
const FONT_WEIGHT = /^(?:normal|bold|bolder|lighter|[1-9]00)$/
const LIST_ITEM = new RegExp(`${S}*(${NUM})(?:${S}*,${S}*|${S}+|${S}*$)`, 'y')
const PATH_TOKEN = new RegExp(`${S}*(?:([MmLlHhVvCcSsQqTtAaZz])|(${NUM}))${S}*,?`, 'y')
const TRANSFORM = new RegExp(`${S}*(translate|scale|rotate|matrix)${S}*\\(([^()]*)\\)${S}*,?`, 'y')
const PROLOGUE = new RegExp(
  `^${S}*<\\?xml${S}+version="1\\.[0-9]"(?:${S}+encoding="[A-Za-z0-9._-]+")?(?:${S}+standalone="(?:yes|no)")?${S}*\\?>`,
)
const FORBIDDEN_MARKUP = /<[!?]|xmlns:/i
const FORBIDDEN_RANGES: [number, number][] = [
  [0x00, 0x1f],
  [0x7f, 0x9f],
  [0xad, 0xad],
  [0x600, 0x605],
  [0x61c, 0x61c],
  [0x6dd, 0x6dd],
  [0x70f, 0x70f],
  [0x180e, 0x180e],
  [0x200b, 0x200f],
  [0x202a, 0x202e],
  [0x2060, 0x2064],
  [0x2066, 0x206f],
  [0xd800, 0xdfff],
  [0xe000, 0xf8ff],
  [0xfdd0, 0xfdef],
  [0xfeff, 0xfeff],
  [0xfff9, 0xfffb],
  [0xfffe, 0xffff],
  [0xe0000, 0xe007f],
  [0xf0000, 0x10ffff],
]
const ASPECT = /^(?:none|x(?:Min|Mid|Max)Y(?:Min|Mid|Max))(?: (?:meet|slice))?$/
const ASCII_BLANK = /^[ \t\r\n]*$/

const COLOR_NAMES: ReadonlySet<string> = new Set(
  (
    'black white gray grey silver red green blue yellow orange purple pink brown teal navy maroon olive lime aqua ' +
    'fuchsia cyan magenta gold coral salmon tomato crimson indigo violet khaki beige ivory lavender transparent ' +
    'none currentColor'
  ).split(' '),
)
const BASELINES: ReadonlySet<string> = new Set(
  'auto middle central hanging alphabetic text-before-edge text-after-edge mathematical ideographic'.split(
    ' ',
  ),
)
const TRANSFORM_ARGS: Record<string, [number, number]> = {
  translate: [1, 2],
  scale: [1, 2],
  rotate: [1, 3],
  matrix: [6, 6],
}

interface IdRules {
  id: RegExp
  ref: RegExp
}

function idRules(chars: number): IdRules {
  return {
    id: new RegExp(`^${ID_PATTERN}{0,${chars - 1}}$`),
    ref: new RegExp(`^url\\(#(${ID_PATTERN}{0,${chars - 1}})\\)$`),
  }
}

class Rejected extends Error {}

function reject(reason: string): never {
  throw new Rejected(reason)
}

function strip(value: string): string {
  return value.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, '')
}

function toNumber(value: string): number | null {
  if (!NUMBER.test(value)) return null
  const number = Number(value)
  if (!Number.isFinite(number) || Math.abs(number) > MAX_COORDINATE) return null
  return number
}

function numbers(value: string): number[] | null {
  const text = strip(value)
  if (!text || text.length > 2000) return null
  const found: number[] = []
  let position = 0
  while (position < text.length) {
    LIST_ITEM.lastIndex = position
    const match = LIST_ITEM.exec(text)
    if (match === null) return null
    const number = toNumber(match[1] ?? '')
    if (number === null) return null
    found.push(number)
    position = LIST_ITEM.lastIndex
  }
  return found
}

function isNumber(value: string): boolean {
  return toNumber(strip(value)) !== null
}

function isSize(value: string): boolean {
  const number = toNumber(strip(value))
  return number !== null && number >= 0
}

function isUnit(value: string): boolean {
  const number = toNumber(strip(value))
  return number !== null && number >= 0 && number <= 1
}

function isStrokeWidth(value: string): boolean {
  const number = toNumber(strip(value))
  return number !== null && number >= 0 && number <= 100
}

function isPaint(value: string): boolean {
  const text = strip(value)
  return HEX.test(text) || COLOR_NAMES.has(text)
}

function isPoints(value: string): boolean {
  const found = numbers(value)
  return found !== null && found.length >= 2 && found.length % 2 === 0
}

function isDasharray(value: string): boolean {
  const found = numbers(value)
  return found !== null && found.length >= 1 && found.length <= 8 && found.every((n) => n >= 0.5)
}

function isPath(value: string): boolean {
  if (new TextEncoder().encode(value).length > MAX_PATH_BYTES) return false
  const text = strip(value)
  if (!text) return false
  let position = 0
  let first = true
  while (position < text.length) {
    PATH_TOKEN.lastIndex = position
    const match = PATH_TOKEN.exec(text)
    if (match === null) return false
    const command = match[1]
    const number = match[2]
    if (first && (command === undefined || !'Mm'.includes(command))) return false
    first = false
    if (number !== undefined && toNumber(number) === null) return false
    position = PATH_TOKEN.lastIndex
  }
  return true
}

function isTransform(value: string): boolean {
  const text = strip(value)
  if (!text || text.length > 300) return false
  let position = 0
  while (position < text.length) {
    TRANSFORM.lastIndex = position
    const match = TRANSFORM.exec(text)
    if (match === null) return false
    const args = numbers(match[2] ?? '')
    const range = TRANSFORM_ARGS[match[1] ?? '']
    if (args === null || range === undefined || args.length < range[0] || args.length > range[1])
      return false
    position = TRANSFORM.lastIndex
  }
  return true
}

function isViewBox(value: string): boolean {
  const found = numbers(value)
  if (found === null || found.length !== 4) return false
  const width = found[2] as number
  const height = found[3] as number
  return width >= 1 && width <= MAX_ROOT_SIZE && height >= 1 && height <= MAX_ROOT_SIZE
}

function isRootSize(value: string): boolean {
  const number = toNumber(strip(value))
  return number !== null && number >= 1 && number <= MAX_ROOT_SIZE
}

function isFontSize(value: string): boolean {
  const match = FONT_SIZE.exec(strip(value))
  if (match === null) return false
  const number = toNumber(match[1] ?? '')
  return number !== null && number >= 1 && number <= 200
}

function oneOf(...allowed: string[]): (value: string) => boolean {
  const options = new Set(allowed)
  return (value) => options.has(strip(value))
}

const ATTRIBUTES: Record<string, (value: string) => boolean> = {
  x: isNumber,
  y: isNumber,
  x1: isNumber,
  y1: isNumber,
  x2: isNumber,
  y2: isNumber,
  cx: isNumber,
  cy: isNumber,
  refX: isNumber,
  refY: isNumber,
  r: isSize,
  rx: isSize,
  ry: isSize,
  width: isSize,
  height: isSize,
  markerWidth: isSize,
  markerHeight: isSize,
  points: isPoints,
  d: isPath,
  transform: isTransform,
  viewBox: isViewBox,
  fill: isPaint,
  stroke: isPaint,
  'stroke-width': isStrokeWidth,
  opacity: isUnit,
  'fill-opacity': isUnit,
  'stroke-opacity': isUnit,
  'stroke-dasharray': isDasharray,
  'stroke-linecap': oneOf('butt', 'round', 'square'),
  'stroke-linejoin': oneOf('miter', 'round', 'bevel'),
  'font-family': (value) => FONT_FAMILY.test(strip(value)),
  'font-size': isFontSize,
  'font-weight': (value) => FONT_WEIGHT.test(strip(value)),
  'text-anchor': oneOf('start', 'middle', 'end'),
  'dominant-baseline': (value) => BASELINES.has(strip(value)),
  orient: (value) => ['auto', 'auto-start-reverse'].includes(strip(value)) || isNumber(value),
  markerUnits: oneOf('strokeWidth', 'userSpaceOnUse'),
  preserveAspectRatio: (value) => ASPECT.test(strip(value)),
  'font-style': oneOf('normal', 'italic'),
  'fill-rule': oneOf('nonzero', 'evenodd'),
  'clip-rule': oneOf('nonzero', 'evenodd'),
  'letter-spacing': (value) => isNumber(value) && Math.abs(Number(strip(value))) <= 50,
}
const REFERENCES: ReadonlySet<string> = new Set(['marker-start', 'marker-end'])

function checkText(text: string): string {
  const flat = text.replace(/[ \t\r\n]+/g, ' ')
  for (const char of flat) {
    const code = char.codePointAt(0) as number
    if (FORBIDDEN_RANGES.some(([low, high]) => code >= low && code <= high)) {
      reject('the diagram text contained a control or invisible character')
    }
  }
  return flat
}

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

function escapeAttribute(text: string): string {
  return escapeText(text).replace(/"/g, '&quot;')
}

function byteLength(text: string): number {
  return new TextEncoder().encode(text).length
}

function formatNumber(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(4)))
}

function parse(text: string): Element {
  if (byteLength(text) > MAX_BYTES) reject('the diagram is larger than allowed')
  const body = strip(text.replace(PROLOGUE, ''))
  if (!body.startsWith('<svg')) reject('the answer was not an SVG document')
  if (FORBIDDEN_MARKUP.test(body)) reject('the diagram contained markup that is not allowed')
  let parsed: Document
  try {
    parsed = new DOMParser().parseFromString(body, 'application/xml')
  } catch {
    return reject('the diagram is not well-formed SVG')
  }
  if (parsed.getElementsByTagName('parsererror').length > 0) {
    reject('the diagram is not well-formed SVG')
  }
  return parsed.documentElement
}

interface Flat {
  element: Element
  name: string
}

function structure(root: Element): Flat[] {
  const flat: Flat[] = []
  const stack: [Element, number][] = [[root, 1]]
  while (stack.length > 0) {
    const [element, depth] = stack.pop() as [Element, number]
    if (depth > MAX_DEPTH) reject('the diagram is nested too deeply')
    if (element.namespaceURI !== SVG_NS) reject('the diagram contained a foreign element')
    flat.push({ element, name: element.localName })
    if (flat.length > MAX_ELEMENTS) reject('the diagram has too many elements')
    const children = Array.from(element.children)
    for (let index = children.length - 1; index >= 0; index -= 1) {
      stack.push([children[index] as Element, depth + 1])
    }
  }
  return flat
}

function ownAttributes(element: Element): [string, string][] {
  const out: [string, string][] = []
  for (const attribute of Array.from(element.attributes)) {
    if (attribute.name === 'xmlns') {
      if (attribute.value !== SVG_NS) reject('the diagram declared another namespace')
      continue
    }
    if (attribute.namespaceURI !== null || attribute.prefix) {
      reject('the diagram used a namespaced attribute')
    }
    out.push([attribute.name, attribute.value])
  }
  return out
}

function collectIds(flat: Flat[], rules: IdRules): Map<string, string> {
  const ids = new Map<string, string>()
  for (const { element, name } of flat) {
    const value = element.getAttribute('id')
    if (value === null) continue
    if (!rules.id.test(value)) reject('the diagram has an invalid id')
    if (ids.has(value)) reject('the diagram repeats an id')
    ids.set(value, name)
  }
  return ids
}

function attributesOf(
  element: Element,
  name: string,
  ids: Map<string, string>,
  rules: IdRules,
): [string, string][] {
  const out: [string, string][] = []
  for (const [key, rawValue] of ownAttributes(element)) {
    const value = strip(rawValue).replace(/[ \t\r\n]+/g, ' ')
    if (key === 'id') {
      out.push([key, value])
      continue
    }
    if (REFERENCES.has(key)) {
      const match = rules.ref.exec(value)
      if (match === null || ids.get(match[1] ?? '') !== 'marker') {
        reject('the diagram referred to something other than one of its own markers')
      }
      out.push([key, value])
      continue
    }
    const check = ATTRIBUTES[key]
    if (check === undefined) reject(`the diagram used an attribute that is not allowed on ${name}`)
    let valid: boolean
    if (name === 'svg' && (key === 'width' || key === 'height')) valid = isRootSize(value)
    else if (key === 'viewBox' && name !== 'svg' && name !== 'marker') valid = false
    else valid = (check as (value: string) => boolean)(value)
    if (!valid) reject(`the diagram had an invalid ${key} value`)
    out.push([key, value])
  }
  return out
}

function emit(element: Element, ids: Map<string, string>, rules: IdRules, root: boolean): string {
  const name = element.localName
  if (!ELEMENTS.has(name) || (name === 'svg' && !root))
    reject('the diagram used a disallowed element')
  const attributes = attributesOf(element, name, ids, rules)
  if (root) {
    const keys = new Set(attributes.map(([key]) => key))
    const viewBox = attributes.find(([key]) => key === 'viewBox')?.[1]
    if (viewBox === undefined) reject('the diagram has no viewBox')
    const box = numbers(viewBox as string) ?? [0, 0, 0, 0]
    if (!keys.has('width')) attributes.push(['width', formatNumber(box[2] as number)])
    if (!keys.has('height')) attributes.push(['height', formatNumber(box[3] as number)])
    attributes.unshift(['xmlns', SVG_NS])
  }
  const rendered = attributes.map(([key, value]) => ` ${key}="${escapeAttribute(value)}"`).join('')
  if (PLAIN_TEXT_ELEMENTS.has(name)) {
    if (element.children.length > 0) reject(`the diagram's ${name} held more than text`)
    const text = checkText(element.textContent ?? '')
    if (Array.from(text).length > MAX_TEXT_CHARS) reject(`the diagram's ${name} is too long`)
    return `<${name}${rendered}>${escapeText(text)}</${name}>`
  }
  const parts: string[] = []
  const isText = TEXT_ELEMENTS.has(name)
  for (const child of Array.from(element.childNodes)) {
    if (child.nodeType === 1) {
      parts.push(emit(child as Element, ids, rules, false))
    } else if (child.nodeType === 3) {
      const value = child.nodeValue ?? ''
      if (isText) parts.push(escapeText(checkText(value)))
      else if (!ASCII_BLANK.test(value)) reject('the diagram had loose text outside a text element')
    } else {
      reject('the diagram contained a node that is not allowed')
    }
  }
  return `<${name}${rendered}>${parts.join('')}</${name}>`
}

export type Sanitized = { ok: true; svg: string } | { ok: false; reason: string }

export function sanitizeSvg(text: string, idChars = MODEL_ID_CHARS): Sanitized {
  try {
    if (typeof text !== 'string') reject('the diagram was not text')
    const root = parse(text)
    const flat = structure(root)
    if (root.localName !== 'svg') reject('the answer was not an SVG document')
    const rules = idRules(idChars)
    const ids = collectIds(flat, rules)
    const svg = emit(root, ids, rules, true)
    if (byteLength(svg) > MAX_BYTES) reject('the diagram is larger than allowed')
    return { ok: true, svg }
  } catch (error) {
    if (error instanceof Rejected) return { ok: false, reason: error.message }
    return { ok: false, reason: 'the diagram could not be checked' }
  }
}

export function cleanCaption(text: string): string | null {
  try {
    const flat = strip(checkText(text))
    if (!flat || Array.from(flat).length > MAX_CAPTION_CHARS) return null
    return flat
  } catch {
    return null
  }
}

const FIGURE =
  /^<figure class="agnes-diagram" data-agnes-diagram="1"><figcaption>([^<>]*)<\/figcaption>(<svg[\s\S]*<\/svg>)<\/figure>\n?$/

function decodeCaption(escaped: string): string | null {
  if (/&/.test(escaped.replace(/&(?:amp|lt|gt);/g, ''))) return null
  return escaped.replace(/&(amp|lt|gt);/g, (_match, name: string) =>
    name === 'amp' ? '&' : name === 'lt' ? '<' : '>',
  )
}

export interface DiagramFigure {
  caption: string
  svg: string
  src: string
}

export function parseFigure(raw: string): DiagramFigure | null {
  const match = FIGURE.exec(raw)
  if (match === null || /\n[ \t]*\n/.test(raw)) return null
  const decoded = decodeCaption(match[1] ?? '')
  const caption = decoded === null ? null : cleanCaption(decoded)
  if (caption === null) return null
  const checked = sanitizeSvg(match[2] ?? '', STORED_ID_CHARS)
  if (!checked.ok) return null
  return {
    caption,
    svg: checked.svg,
    src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(checked.svg)}`,
  }
}
