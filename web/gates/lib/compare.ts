import pixelmatch from 'pixelmatch'
import { PNG } from 'pngjs'

export interface CompareResult {
  diffRatio: number
  diff: Buffer
  width: number
  height: number
  sizeMismatch: boolean
}

const PAD = { r: 255, g: 0, b: 255, a: 255 } // magenta: "this side had no pixels here"

function padTo(src: PNG, width: number, height: number): PNG {
  if (src.width === width && src.height === height) return src
  const out = new PNG({ width, height })
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      const o = (y * width + x) * 4
      if (x < src.width && y < src.height) {
        const i = (y * src.width + x) * 4
        out.data[o] = src.data[i]!
        out.data[o + 1] = src.data[i + 1]!
        out.data[o + 2] = src.data[i + 2]!
        out.data[o + 3] = src.data[i + 3]!
      } else {
        out.data[o] = PAD.r
        out.data[o + 1] = PAD.g
        out.data[o + 2] = PAD.b
        out.data[o + 3] = PAD.a
      }
    }
  }
  return out
}

/** Pixel diff of two PNG buffers. Different sizes are padded so the delta is visible, never hidden. */
export function comparePng(a: Buffer, b: Buffer): CompareResult {
  const pa = PNG.sync.read(a)
  const pb = PNG.sync.read(b)
  const width = Math.max(pa.width, pb.width)
  const height = Math.max(pa.height, pb.height)
  const sizeMismatch = pa.width !== pb.width || pa.height !== pb.height
  const A = padTo(pa, width, height)
  const B = padTo(pb, width, height)
  const diff = new PNG({ width, height })
  const differing = pixelmatch(A.data, B.data, diff.data, width, height, {
    threshold: 0.1,
    includeAA: false,
  })
  return {
    diffRatio: differing / (width * height),
    diff: PNG.sync.write(diff),
    width,
    height,
    sizeMismatch,
  }
}
