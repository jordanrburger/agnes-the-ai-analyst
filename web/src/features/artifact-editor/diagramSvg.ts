export const SVG_NS = 'http://www.w3.org/2000/svg'
export const MAX_BYTES = 200_000
export const MAX_ELEMENTS = 5000
export const MAX_DEPTH = 12
export const MAX_REFERENCE_DEPTH = 100
export const MAX_REFERENCE_CHAIN = 8
export const MAX_MARKER_VERTICES = 400
export const MIN_DASH = 0.5
export const MAX_REGION_PERCENT = 300
export const MAX_REGION_FRACTION = 3
export const MAX_REGION_SPAN = 2
export const MAX_PATH_BYTES = 8192
export const MAX_ROOT_SIZE = 4000
export const MAX_COORDINATE = 100000
export const MAX_CAPTION_CHARS = 200
export const MAX_TEXT_CHARS = 500
export const MAX_LIST_CHARS = 2000
export const MAX_DASHES = 32
export const MAX_FILTERS = 32
export const MAX_FILTER_PRIMITIVES = 16
export const MAX_FILTERED = 200
export const MAX_BLUR = 50
export const MAX_MORPHOLOGY = 50
export const MAX_OCTAVES = 6
export const MAX_DISPLACEMENT = 500
export const MAX_PERCENT = 1000

const SHAPES: ReadonlySet<string> = new Set([
  'path',
  'rect',
  'circle',
  'ellipse',
  'line',
  'polyline',
  'polygon',
])
const GRAPHICS: ReadonlySet<string> = new Set([...SHAPES, 'g', 'text', 'use'])
const GRADIENTS: ReadonlySet<string> = new Set(['linearGradient', 'radialGradient'])
const PAINT_SERVERS: ReadonlySet<string> = new Set([...GRADIENTS, 'pattern'])
const PRIMITIVES: ReadonlySet<string> = new Set([
  'feGaussianBlur',
  'feTurbulence',
  'feDisplacementMap',
  'feColorMatrix',
  'feOffset',
  'feBlend',
  'feComposite',
  'feMerge',
  'feFlood',
  'feMorphology',
  'feDropShadow',
])
const USE_TARGETS: ReadonlySet<string> = new Set([...GRAPHICS, 'symbol'])
const TEXT_ELEMENTS: ReadonlySet<string> = new Set(['text', 'tspan'])
const PLAIN_TEXT_ELEMENTS: ReadonlySet<string> = new Set(['title', 'desc'])
const CONTAINER_CHILDREN: ReadonlySet<string> = new Set([
  ...GRAPHICS,
  ...PAINT_SERVERS,
  'title',
  'desc',
  'defs',
  'pattern',
  'clipPath',
  'mask',
  'symbol',
  'marker',
  'filter',
])
const CHILDREN: Record<string, ReadonlySet<string>> = {
  svg: CONTAINER_CHILDREN,
  g: CONTAINER_CHILDREN,
  defs: CONTAINER_CHILDREN,
  marker: CONTAINER_CHILDREN,
  pattern: CONTAINER_CHILDREN,
  mask: CONTAINER_CHILDREN,
  clipPath: CONTAINER_CHILDREN,
  symbol: CONTAINER_CHILDREN,
  use: new Set(['title', 'desc']),
  text: new Set(['tspan']),
  tspan: new Set(['tspan']),
  linearGradient: new Set(['stop']),
  radialGradient: new Set(['stop']),
  filter: PRIMITIVES,
  feMerge: new Set(['feMergeNode']),
}
for (const shape of SHAPES) CHILDREN[shape] = new Set(['title', 'desc'])
const ELEMENTS: ReadonlySet<string> = new Set([
  ...Object.keys(CHILDREN),
  ...PLAIN_TEXT_ELEMENTS,
  'stop',
  'feMergeNode',
  ...PRIMITIVES,
])

const S = '[ \\t\\n\\r\\f\\v]'
const NUM = '[-+]?(?:[0-9]+(?:\\.[0-9]+)?|\\.[0-9]+)(?:[eE][-+]?[0-9]+)?'
const NUMBER = new RegExp(`^${NUM}$`)
const ID_PATTERN = '[A-Za-z][A-Za-z0-9_-]'
const MODEL_ID_CHARS = 30
const STORED_ID_CHARS = 40
const RESULT_NAME = /^[A-Za-z][A-Za-z0-9_-]{0,29}$/
const HEX = /^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/
const COLOR_FN = /^(?:rgba?|hsla?)\(([0-9a-zA-Z.%,+\- /]{1,100})\)$/
const COLOR_COMPONENT = new RegExp(`^(${NUM})(?:%|deg|grad|rad|turn)?$`)
const FONT_FAMILY = /^[A-Za-z0-9 ,'"-]{1,100}$/
const FONT_SIZE = new RegExp(`^(${NUM})(?:px)?$`)
const FONT_WEIGHT = /^(?:normal|bold|bolder|lighter|[1-9]00)$/
const LIST_ITEM = new RegExp(`${S}*(${NUM})(?:${S}*,${S}*|${S}+|${S}*$)`, 'y')
const PATH_TOKEN = new RegExp(`${S}*(?:([MmLlHhVvCcSsQqTtAaZz])|(${NUM}))${S}*,?`, 'y')
const PATH_NUMBER = new RegExp(NUM, 'g')
const TRANSFORM = new RegExp(
  `${S}*(translate|scale|rotate|matrix|skewX|skewY)${S}*\\(([^()]*)\\)${S}*,?`,
  'y',
)
const PROLOGUE = new RegExp(
  `^${S}*<\\?xml${S}+version="1\\.[0-9]"(?:${S}+encoding="[A-Za-z0-9._-]+")?(?:${S}+standalone="(?:yes|no)")?${S}*\\?>`,
)
const FORBIDDEN_MARKUP = /<[!?]|xmlns:/i
const INTEGER = /^[0-9]{1,3}$/
const PERCENT = new RegExp(`^(${NUM})%$`)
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
    'aliceblue antiquewhite aqua aquamarine azure beige bisque black blanchedalmond blue blueviolet brown ' +
    'burlywood cadetblue chartreuse chocolate coral cornflowerblue cornsilk crimson cyan darkblue darkcyan ' +
    'darkgoldenrod darkgray darkgreen darkgrey darkkhaki darkmagenta darkolivegreen darkorange darkorchid ' +
    'darkred darksalmon darkseagreen darkslateblue darkslategray darkslategrey darkturquoise darkviolet ' +
    'deeppink deepskyblue dimgray dimgrey dodgerblue firebrick floralwhite forestgreen fuchsia gainsboro ' +
    'ghostwhite gold goldenrod gray green greenyellow grey honeydew hotpink indianred indigo ivory khaki ' +
    'lavender lavenderblush lawngreen lemonchiffon lightblue lightcoral lightcyan lightgoldenrodyellow ' +
    'lightgray lightgreen lightgrey lightpink lightsalmon lightseagreen lightskyblue lightslategray ' +
    'lightslategrey lightsteelblue lightyellow lime limegreen linen magenta maroon mediumaquamarine ' +
    'mediumblue mediumorchid mediumpurple mediumseagreen mediumslateblue mediumspringgreen mediumturquoise ' +
    'mediumvioletred midnightblue mintcream mistyrose moccasin navajowhite navy oldlace olive olivedrab ' +
    'orange orangered orchid palegoldenrod palegreen paleturquoise palevioletred papayawhip peachpuff peru ' +
    'pink plum powderblue purple rebeccapurple red rosybrown royalblue saddlebrown salmon sandybrown ' +
    'seagreen seashell sienna silver skyblue slateblue slategray slategrey snow springgreen steelblue tan ' +
    'teal thistle tomato turquoise violet wheat white whitesmoke yellow yellowgreen transparent none ' +
    'currentcolor'
  ).split(' '),
)
const BASELINES: ReadonlySet<string> = new Set(
  'auto middle central hanging alphabetic text-before-edge text-after-edge mathematical ideographic'.split(
    ' ',
  ),
)
const BLEND_MODES =
  'normal multiply screen darken lighten overlay color-dodge color-burn hard-light soft-light difference exclusion hue saturation color luminosity'.split(
    ' ',
  )
const TRANSFORM_ARGS: Record<string, [number, number]> = {
  translate: [1, 2],
  scale: [1, 2],
  rotate: [1, 3],
  matrix: [6, 6],
  skewX: [1, 1],
  skewY: [1, 1],
}

interface IdRules {
  id: RegExp
  url: RegExp
  hash: RegExp
}

function idRules(chars: number): IdRules {
  return {
    id: new RegExp(`^${ID_PATTERN}{0,${chars - 1}}$`),
    url: new RegExp(`^url\\(#(${ID_PATTERN}{0,${chars - 1}})\\)$`),
    hash: new RegExp(`^#(${ID_PATTERN}{0,${chars - 1}})$`),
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
  if (!text || text.length > MAX_LIST_CHARS) return null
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

function toPercent(value: string): number | null {
  const match = PERCENT.exec(strip(value))
  if (match === null) return null
  const number = Number(match[1])
  if (!Number.isFinite(number) || Math.abs(number) > MAX_PERCENT) return null
  return number
}

function isNumber(value: string): boolean {
  return toNumber(strip(value)) !== null
}

function isSize(value: string): boolean {
  const number = toNumber(strip(value))
  return number !== null && number >= 0
}

function isLength(value: string): boolean {
  return isNumber(value) || toPercent(value) !== null
}

function isPositiveLength(value: string): boolean {
  const number = toNumber(strip(value))
  if (number !== null) return number > 0
  const percent = toPercent(value)
  return percent !== null && percent > 0
}

function isUnit(value: string): boolean {
  const number = toNumber(strip(value))
  if (number !== null) return number >= 0 && number <= 1
  const percent = toPercent(value)
  return percent !== null && percent >= 0 && percent <= 100
}

function isColor(value: string): boolean {
  const text = strip(value)
  if (HEX.test(text) || COLOR_NAMES.has(text.toLowerCase())) return true
  const match = COLOR_FN.exec(text)
  if (match === null) return false
  const parts = (match[1] ?? '')
    .trim()
    .split(/[ ,/]+/)
    .filter((part) => part !== '')
  if (parts.length < 3 || parts.length > 4) return false
  return parts.every((part) => {
    const component = COLOR_COMPONENT.exec(part)
    return component !== null && toNumber(component[1] ?? '') !== null
  })
}

function isPoints(value: string): boolean {
  const found = numbers(value)
  return found !== null && found.length >= 2 && found.length % 2 === 0
}

function isDasharray(value: string): boolean {
  const found = numbers(value)
  return (
    found !== null &&
    found.length >= 1 &&
    found.length <= MAX_DASHES &&
    found.every((n) => n >= MIN_DASH)
  )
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

function isOrient(value: string): boolean {
  return ['auto', 'auto-start-reverse'].includes(strip(value)) || isNumber(value)
}

function isFontSize(value: string): boolean {
  const match = FONT_SIZE.exec(strip(value))
  if (match === null) return false
  const number = toNumber(match[1] ?? '')
  return number !== null && number >= 0
}

function isDecoration(value: string): boolean {
  return strip(value)
    .split(' ')
    .every((part) => ['none', 'underline', 'overline', 'line-through'].includes(part))
}

function isMiterLimit(value: string): boolean {
  const number = toNumber(strip(value))
  return number !== null && number >= 1
}

function oneOf(...allowed: string[]): (value: string) => boolean {
  const options = new Set(allowed)
  return (value) => options.has(strip(value))
}

function boundedList(low: number, high: number, maximum: number): (value: string) => boolean {
  return (value) => {
    const found = numbers(value)
    return (
      found !== null &&
      found.length >= low &&
      found.length <= high &&
      found.every((item) => item >= 0 && item <= maximum)
    )
  }
}

function boundedNumber(maximum: number): (value: string) => boolean {
  return (value) => {
    const number = toNumber(strip(value))
    return number !== null && Math.abs(number) <= maximum
  }
}

function isOctaves(value: string): boolean {
  const text = strip(value)
  return INTEGER.test(text) && Number(text) <= MAX_OCTAVES
}

function isInput(value: string): boolean {
  const text = strip(value)
  return text === 'SourceGraphic' || text === 'SourceAlpha' || RESULT_NAME.test(text)
}

function isResult(value: string): boolean {
  return RESULT_NAME.test(strip(value))
}

function isMatrixValues(value: string): boolean {
  const found = numbers(value)
  return found !== null && found.length >= 1 && found.length <= 20
}

function isNone(value: string): boolean {
  return strip(value) === 'none'
}

type Check = (value: string) => boolean

class Ref {
  constructor(
    readonly types: ReadonlySet<string>,
    readonly plain: Check | null = null,
    readonly hashed = false,
  ) {}
}

const UNITS = oneOf('userSpaceOnUse', 'objectBoundingBox')
const PAINT = new Ref(PAINT_SERVERS, isColor)

type Spec = Record<string, Check | Ref>

const INHERITED: Spec = {
  fill: PAINT,
  stroke: PAINT,
  'stroke-width': isSize,
  'stroke-opacity': isUnit,
  'fill-opacity': isUnit,
  'stroke-dasharray': isDasharray,
  'stroke-dashoffset': isNumber,
  'stroke-linecap': oneOf('butt', 'round', 'square'),
  'stroke-linejoin': oneOf('miter', 'round', 'bevel'),
  'stroke-miterlimit': isMiterLimit,
  'fill-rule': oneOf('nonzero', 'evenodd'),
  'clip-rule': oneOf('nonzero', 'evenodd'),
  color: isColor,
}
const MARKERS: Spec = {
  'marker-start': new Ref(new Set(['marker']), isNone),
  'marker-mid': new Ref(new Set(['marker']), isNone),
  'marker-end': new Ref(new Set(['marker']), isNone),
}
const TEXT: Spec = {
  'font-family': (value) => FONT_FAMILY.test(strip(value)),
  'font-size': isFontSize,
  'font-weight': (value) => FONT_WEIGHT.test(strip(value)),
  'font-style': oneOf('normal', 'italic', 'oblique'),
  'text-anchor': oneOf('start', 'middle', 'end'),
  'dominant-baseline': (value) => BASELINES.has(strip(value)),
  'letter-spacing': isNumber,
  'text-decoration': isDecoration,
}
const EFFECTS: Spec = {
  opacity: isUnit,
  filter: new Ref(new Set(['filter']), isNone),
  'clip-path': new Ref(new Set(['clipPath']), isNone),
  mask: new Ref(new Set(['mask']), isNone),
}
const ALL: Spec = { ...INHERITED, ...TEXT, ...EFFECTS, transform: isTransform }
const ROOT_ATTRIBUTES: Spec = Object.fromEntries(
  Object.entries(ALL).filter(([key]) => key !== 'transform'),
)
const REGION: Spec = {
  x: isLength,
  y: isLength,
  width: isPositiveLength,
  height: isPositiveLength,
}
const PRIMITIVE: Spec = { ...REGION, result: isResult }
const ASPECT_ATTRIBUTE: Spec = { preserveAspectRatio: (value) => ASPECT.test(strip(value)) }
const POSITION: Spec = { x: isNumber, y: isNumber, dx: isNumber, dy: isNumber }

const ELEMENT_ATTRIBUTES: Record<string, Spec> = {
  svg: {
    ...ROOT_ATTRIBUTES,
    viewBox: isViewBox,
    width: isRootSize,
    height: isRootSize,
    ...ASPECT_ATTRIBUTE,
  },
  g: { ...ALL },
  defs: {},
  title: {},
  desc: {},
  path: { ...ALL, ...MARKERS, d: isPath },
  rect: {
    ...ALL,
    x: isNumber,
    y: isNumber,
    width: isSize,
    height: isSize,
    rx: isSize,
    ry: isSize,
  },
  circle: { ...ALL, cx: isNumber, cy: isNumber, r: isSize },
  ellipse: { ...ALL, cx: isNumber, cy: isNumber, rx: isSize, ry: isSize },
  line: { ...ALL, ...MARKERS, x1: isNumber, y1: isNumber, x2: isNumber, y2: isNumber },
  polyline: { ...ALL, ...MARKERS, points: isPoints },
  polygon: { ...ALL, ...MARKERS, points: isPoints },
  text: { ...ALL, ...POSITION },
  tspan: { ...ALL, ...POSITION },
  use: {
    ...ALL,
    href: new Ref(USE_TARGETS, null, true),
    x: isNumber,
    y: isNumber,
    width: isSize,
    height: isSize,
  },
  symbol: { ...INHERITED, ...TEXT, viewBox: isViewBox, ...ASPECT_ATTRIBUTE },
  marker: {
    ...INHERITED,
    ...TEXT,
    viewBox: isViewBox,
    refX: isNumber,
    refY: isNumber,
    markerWidth: isSize,
    markerHeight: isSize,
    orient: isOrient,
    markerUnits: oneOf('strokeWidth', 'userSpaceOnUse'),
    ...ASPECT_ATTRIBUTE,
  },
  linearGradient: {
    x1: isLength,
    y1: isLength,
    x2: isLength,
    y2: isLength,
    gradientUnits: UNITS,
    gradientTransform: isTransform,
    spreadMethod: oneOf('pad', 'reflect', 'repeat'),
  },
  radialGradient: {
    cx: isLength,
    cy: isLength,
    r: isLength,
    fx: isLength,
    fy: isLength,
    gradientUnits: UNITS,
    gradientTransform: isTransform,
    spreadMethod: oneOf('pad', 'reflect', 'repeat'),
  },
  stop: { offset: isUnit, 'stop-color': isColor, 'stop-opacity': isUnit },
  pattern: {
    ...INHERITED,
    ...TEXT,
    ...REGION,
    patternUnits: UNITS,
    patternContentUnits: UNITS,
    patternTransform: isTransform,
    viewBox: isViewBox,
    ...ASPECT_ATTRIBUTE,
  },
  clipPath: { ...INHERITED, ...TEXT, clipPathUnits: UNITS, transform: isTransform },
  mask: { ...INHERITED, ...TEXT, ...REGION, maskUnits: UNITS, maskContentUnits: UNITS },
  filter: { ...REGION, filterUnits: UNITS, primitiveUnits: oneOf('userSpaceOnUse') },
  feGaussianBlur: { ...PRIMITIVE, in: isInput, stdDeviation: boundedList(1, 2, MAX_BLUR) },
  feOffset: { ...PRIMITIVE, in: isInput, dx: isNumber, dy: isNumber },
  feFlood: { ...PRIMITIVE, 'flood-color': isColor, 'flood-opacity': isUnit },
  feColorMatrix: {
    ...PRIMITIVE,
    in: isInput,
    type: oneOf('matrix', 'saturate', 'hueRotate', 'luminanceToAlpha'),
    values: isMatrixValues,
  },
  feBlend: { ...PRIMITIVE, in: isInput, in2: isInput, mode: oneOf(...BLEND_MODES) },
  feComposite: {
    ...PRIMITIVE,
    in: isInput,
    in2: isInput,
    operator: oneOf('over', 'in', 'out', 'atop', 'xor', 'arithmetic', 'lighter'),
    k1: isNumber,
    k2: isNumber,
    k3: isNumber,
    k4: isNumber,
  },
  feMerge: { ...PRIMITIVE },
  feMergeNode: { in: isInput },
  feMorphology: {
    ...PRIMITIVE,
    in: isInput,
    operator: oneOf('erode', 'dilate'),
    radius: boundedList(1, 2, MAX_MORPHOLOGY),
  },
  feTurbulence: {
    ...PRIMITIVE,
    baseFrequency: boundedList(1, 2, 100),
    numOctaves: isOctaves,
    seed: isNumber,
    stitchTiles: oneOf('stitch', 'noStitch'),
    type: oneOf('fractalNoise', 'turbulence'),
  },
  feDisplacementMap: {
    ...PRIMITIVE,
    in: isInput,
    in2: isInput,
    scale: boundedNumber(MAX_DISPLACEMENT),
    xChannelSelector: oneOf('R', 'G', 'B', 'A'),
    yChannelSelector: oneOf('R', 'G', 'B', 'A'),
  },
  feDropShadow: {
    ...PRIMITIVE,
    in: isInput,
    stdDeviation: boundedList(1, 2, MAX_BLUR),
    dx: isNumber,
    dy: isNumber,
    'flood-color': isColor,
    'flood-opacity': isUnit,
  },
}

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
  return Number.isInteger(value) ? String(value) : String(Math.round(value * 10_000) / 10_000)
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

interface Context {
  rules: IdRules
  ids: Map<string, string>
  elements: Map<string, Element>
  edges: Map<Element, [string, string][]>
  extent: number
  inMarker: number
}

function collectIds(flat: Flat[], rules: IdRules): Pick<Context, 'ids' | 'elements'> {
  const ids = new Map<string, string>()
  const elements = new Map<string, Element>()
  for (const { element, name } of flat) {
    const value = element.getAttribute('id')
    if (value === null) continue
    if (!rules.id.test(value)) reject('the diagram has an invalid id')
    if (ids.has(value)) reject('the diagram repeats an id')
    ids.set(value, name)
    elements.set(value, element)
  }
  return { ids, elements }
}

function resolve(check: Ref, key: string, value: string, element: Element, ctx: Context): string {
  const match = (check.hashed ? ctx.rules.hash : ctx.rules.url).exec(value)
  if (match === null) {
    if (check.plain !== null && check.plain(value)) return value
    return reject(`the diagram had an invalid ${key} value`)
  }
  const target = match[1] as string
  const kind = ctx.ids.get(target)
  if (kind === undefined || !check.types.has(kind)) {
    reject('the diagram referred to something that is not in the drawing or is of the wrong kind')
  }
  if (key.startsWith('marker-') && ctx.inMarker > 0) {
    reject('a marker in the diagram uses another marker')
  }
  const edgeKind =
    key === 'href'
      ? 'use'
      : key === 'filter'
        ? 'filter'
        : key.startsWith('marker-')
          ? 'marker'
          : 'ref'
  const list = ctx.edges.get(element) ?? []
  list.push([target, edgeKind])
  ctx.edges.set(element, list)
  return value
}

function attributesOf(element: Element, name: string, ctx: Context): [string, string][] {
  const out: [string, string][] = []
  const allowed = ELEMENT_ATTRIBUTES[name] as Spec
  for (const [key, rawValue] of ownAttributes(element)) {
    const value = strip(rawValue).replace(/[ \t\r\n]+/g, ' ')
    if (key === 'id') {
      out.push([key, value])
      continue
    }
    const check = Object.prototype.hasOwnProperty.call(allowed, key) ? allowed[key] : undefined
    if (check === undefined) reject(`the diagram used an attribute that is not allowed on ${name}`)
    if (check instanceof Ref) {
      out.push([key, resolve(check, key, value, element, ctx)])
      continue
    }
    if (!(check as Check)(value)) reject(`the diagram had an invalid ${key} value`)
    out.push([key, value])
  }
  return out
}

function checkRegion(node: Element, units: string, ctx: Context): void {
  for (const key of ['x', 'y', 'width', 'height']) {
    const value = node.getAttribute(key)
    if (value === null) continue
    const text = strip(value)
    const percent = toPercent(text)
    let found: number
    let limit: number
    if (percent !== null) {
      found = Math.abs(percent)
      limit = MAX_REGION_PERCENT
    } else {
      const number = toNumber(text)
      if (number === null) continue
      found = Math.abs(number)
      limit = units === 'objectBoundingBox' ? MAX_REGION_FRACTION : MAX_REGION_SPAN * ctx.extent
    }
    if (found > limit) reject('a filter in the diagram covers an area that is too large')
  }
}

function checkFilter(element: Element, ctx: Context): void {
  const children = Array.from(element.children)
  if (children.length > MAX_FILTER_PRIMITIVES) reject('a filter in the diagram has too many steps')
  checkRegion(element, strip(element.getAttribute('filterUnits') ?? 'objectBoundingBox'), ctx)
  const primitiveUnits = strip(element.getAttribute('primitiveUnits') ?? 'userSpaceOnUse')
  for (const child of children) checkRegion(child, primitiveUnits, ctx)
  const results = new Set<string>()
  const known = (node: Element, key: string) => {
    const value = node.getAttribute(key)
    if (value === null) return
    const text = strip(value)
    if (text !== 'SourceGraphic' && text !== 'SourceAlpha' && !results.has(text)) {
      reject('a filter in the diagram used an input that does not exist')
    }
  }
  for (const child of children) {
    const name = child.localName
    known(child, 'in')
    known(child, 'in2')
    if (name === 'feMerge') for (const node of Array.from(child.children)) known(node, 'in')
    if (name === 'feColorMatrix') {
      const kind = strip(child.getAttribute('type') ?? 'matrix')
      const values = child.getAttribute('values')
      if (values !== null) {
        const found = numbers(values)
        const expected = ({ matrix: 20, saturate: 1, hueRotate: 1 } as Record<string, number>)[kind]
        if (found === null || expected === undefined || found.length !== expected) {
          reject('a filter in the diagram has the wrong number of colour matrix values')
        }
      }
    }
    const result = child.getAttribute('result')
    if (result !== null) results.add(strip(result))
  }
}

function emit(element: Element, ctx: Context, root: boolean, parent: string | null): string {
  const name = element.localName
  if (!ELEMENTS.has(name) || (name === 'svg' && !root))
    reject('the diagram used a disallowed element')
  if (parent !== null && !(CHILDREN[parent] ?? new Set<string>()).has(name)) {
    reject('the diagram placed an element where it is not allowed')
  }
  if (name === 'filter') checkFilter(element, ctx)
  if (name === 'use' && ctx.inMarker > 0) reject('a marker in the diagram reuses other shapes')
  if (name === 'marker') ctx.inMarker += 1
  try {
    return emitBody(element, name, ctx, root)
  } finally {
    if (name === 'marker') ctx.inMarker -= 1
  }
}

function emitBody(element: Element, name: string, ctx: Context, root: boolean): string {
  const attributes = attributesOf(element, name, ctx)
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
      parts.push(emit(child as Element, ctx, false, name))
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

function countVertices(element: Element): number {
  const name = element.localName
  if (name === 'line') return 2
  if (name === 'polyline' || name === 'polygon') {
    return Math.floor((numbers(element.getAttribute('points') ?? '') ?? []).length / 2)
  }
  if (name === 'path') {
    const text = element.getAttribute('d') ?? ''
    return (text.match(PATH_NUMBER) ?? []).length + (text.match(/[Zz]/g) ?? []).length
  }
  return 1
}

function checkReferences(root: Element, ctx: Context): void {
  const memo = new Map<Element, [number, number, number]>()
  const active = new Set<Element>()
  const visit = (element: Element, depth: number): [number, number, number] => {
    const cached = memo.get(element)
    if (cached !== undefined) return cached
    if (depth > MAX_REFERENCE_DEPTH) reject("the diagram's references are nested too deeply")
    if (active.has(element)) reject('the diagram refers to itself')
    active.add(element)
    let nodes = 1
    let filtered = 0
    let chain = 0
    for (const child of Array.from(element.children)) {
      const [childNodes, childFiltered, childChain] = visit(child, depth + 1)
      nodes += childNodes
      filtered += childFiltered
      chain = Math.max(chain, childChain)
    }
    for (const [target, kind] of ctx.edges.get(element) ?? []) {
      const [rawNodes, rawFiltered, targetChain] = visit(
        ctx.elements.get(target) as Element,
        depth + 1,
      )
      if (GRADIENTS.has(ctx.ids.get(target) ?? '')) continue
      let targetNodes = rawNodes
      let targetFiltered = rawFiltered
      if (kind === 'marker') {
        const vertices = countVertices(element)
        if (vertices > MAX_MARKER_VERTICES) reject('a shape with markers has too many points')
        targetNodes *= Math.max(1, vertices)
        targetFiltered *= Math.max(1, vertices)
      }
      nodes += targetNodes
      filtered += targetFiltered + (kind === 'filter' ? 1 : 0)
      chain = Math.max(chain, targetChain + 1)
    }
    if (chain > MAX_REFERENCE_CHAIN) reject("the diagram's references are chained too deeply")
    active.delete(element)
    const result: [number, number, number] = [
      Math.min(nodes, MAX_ELEMENTS + 1),
      Math.min(filtered, MAX_FILTERED + 1),
      chain,
    ]
    memo.set(element, result)
    return result
  }
  const [nodes, filtered] = visit(root, 1)
  if (nodes > MAX_ELEMENTS) reject('the diagram expands to too many elements')
  if (filtered > MAX_FILTERED) reject('the diagram applies filters too many times')
}

export type Sanitized = { ok: true; svg: string } | { ok: false; reason: string }

export function sanitizeSvg(text: string, idChars = MODEL_ID_CHARS): Sanitized {
  try {
    if (typeof text !== 'string') reject('the diagram was not text')
    const root = parse(text)
    const flat = structure(root)
    if (root.localName !== 'svg') reject('the answer was not an SVG document')
    if (flat.filter(({ name }) => name === 'filter').length > MAX_FILTERS) {
      reject('the diagram has too many filters')
    }
    const rules = idRules(idChars)
    const box = numbers(root.getAttribute('viewBox') ?? '')
    const extent =
      box !== null && box.length === 4 ? Math.max(box[2] as number, box[3] as number) : 0
    const ctx: Context = {
      rules,
      ...collectIds(flat, rules),
      edges: new Map(),
      extent,
      inMarker: 0,
    }
    const svg = emit(root, ctx, true, null)
    checkReferences(root, ctx)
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
