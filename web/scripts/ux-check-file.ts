import { readFileSync, readdirSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

interface Detector {
  PRINCIPLE: string
  SCANNED: string[]
  FILES: RegExp
  findings: (source: string, file: string) => { line: number; what: string }[]
}

interface Exemption {
  kind: string
  count?: number
}

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const SRC = join(WEB, 'src')
const DETECTORS = join(SRC, 'patterns', 'ux-detectors')

const file = resolve(process.argv[2] ?? '')
const rel = relative(SRC, file).split('\\').join('/')
const skipped = rel.startsWith('..') || /\.(test|stories)\.tsx?$/.test(rel) || rel.endsWith('.d.ts')

if (!skipped) {
  const source = readFileSync(file, 'utf8')
  const exemptions = JSON.parse(readFileSync(join(WEB, 'ux-exemptions.json'), 'utf8')) as Record<
    string,
    Record<string, Exemption>
  >
  const problems: string[] = []
  for (const name of readdirSync(DETECTORS)
    .filter((n) => n.endsWith('.ts'))
    .sort()) {
    const detector = (await import(pathToFileURL(join(DETECTORS, name)).href)) as Detector
    if (!detector.FILES.test(rel)) continue
    if (!detector.SCANNED.some((dir) => dir === '' || rel.startsWith(`${dir}/`))) continue
    const hits = detector.findings(source, file)
    const entry = exemptions[detector.PRINCIPLE]?.[rel]
    const allowed = entry ? (entry.count ?? Number.POSITIVE_INFINITY) : 0
    if (hits.length <= allowed) continue
    const where = hits.map((h) => (h.line > 0 ? `line ${h.line}: ${h.what}` : h.what)).join('; ')
    problems.push(
      `${detector.PRINCIPLE}: ${hits.length} found, ${allowed} allowed — ${where}. Fix it per docs/ux-principles/${detector.PRINCIPLE}.md (the guard: src/patterns/ux-${name.replace(/\.ts$/, '')}.test.ts).`,
    )
  }
  if (problems.length > 0) {
    process.stderr.write(`ux-check: ${rel}\n${problems.map((p) => `  ${p}`).join('\n')}\n`)
    process.exitCode = 2
  }
}
