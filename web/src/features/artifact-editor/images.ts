export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'] as const
export const IMAGE_BUDGET_CHARS = 700_000
export const IMAGE_TYPE_ERROR = 'Only PNG, JPEG, GIF and WebP images can be added.'
export const IMAGE_SIZE_ERROR =
  'This image is too large, even after shrinking it. Use a smaller one.'

const MAX_SIDE = 1800
const MIN_SIDE = 480

export type PreparedImage = { src: string; alt: string } | { error: string }

export function isImageType(type: string): boolean {
  return (IMAGE_TYPES as readonly string[]).includes(type)
}

function read(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.onerror = () => reject(reader.error ?? new Error('Could not read the image'))
    reader.readAsDataURL(blob)
  })
}

function encode(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob | null> {
  return new Promise((resolve) => canvas.toBlob(resolve, type, quality))
}

function hasTransparency(
  context: CanvasRenderingContext2D,
  width: number,
  height: number,
): boolean {
  const { data } = context.getImageData(0, 0, width, height)
  for (let i = 3; i < data.length; i += 4) {
    if ((data[i] ?? 255) < 255) return true
  }
  return false
}

async function shrink(file: File): Promise<string | null> {
  const bitmap = await createImageBitmap(file)
  const longest = Math.max(bitmap.width, bitmap.height)
  let side = Math.min(longest, MAX_SIDE)
  const keepPng = file.type === 'image/png'
  while (side >= MIN_SIDE) {
    const scale = side / longest
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const context = canvas.getContext('2d')
    if (!context) return null
    context.drawImage(bitmap, 0, 0, width, height)
    const transparent = keepPng && hasTransparency(context, width, height)
    const attempts: [string, number | undefined][] =
      keepPng || transparent
        ? [['image/png', undefined]]
        : [
            ['image/jpeg', 0.88],
            ['image/jpeg', 0.72],
          ]
    if (keepPng && !transparent) attempts.push(['image/jpeg', 0.85], ['image/jpeg', 0.7])
    for (const [type, quality] of attempts) {
      const blob = await encode(canvas, type, quality)
      if (!blob) continue
      const url = await read(blob)
      if (url.length <= IMAGE_BUDGET_CHARS) {
        bitmap.close()
        return url
      }
    }
    side = Math.floor(side * 0.75)
  }
  bitmap.close()
  return null
}

export async function prepareImage(file: File): Promise<PreparedImage> {
  if (!isImageType(file.type)) return { error: IMAGE_TYPE_ERROR }
  const alt = file.name
    .replace(/\.[^.]+$/, '')
    .replace(/[_-]+/g, ' ')
    .trim()
  try {
    const original = await read(file)
    if (original.length <= IMAGE_BUDGET_CHARS) return { src: original, alt }
    if (file.type === 'image/gif') return { error: IMAGE_SIZE_ERROR }
    const smaller = await shrink(file)
    return smaller ? { src: smaller, alt } : { error: IMAGE_SIZE_ERROR }
  } catch {
    return { error: 'Could not read this image.' }
  }
}
