const TRAILERS: readonly RegExp[] = [
  /```sources[ \t]*\r?\n/i,
  /```next_actions[ \t]*\r?\n/i,
  /```run_report[ \t]*\r?\n/i,
  /```setup_choices[ \t]*\r?\n/i,
  /```settings_change[ \t]*\r?\n/i,
  /```builder_patch[ \t]*\r?\n/i,
]

const stripFence = (markdown: string, open: RegExp): string => {
  let out = markdown
  for (;;) {
    const match = open.exec(out)
    if (!match) return out
    const bodyStart = match.index + match[0].length
    const close = out.indexOf('```', bodyStart)
    if (close === -1) return out
    out = out.slice(0, match.index) + out.slice(close + 3)
  }
}

export const stripTrailerFences = (markdown: string): string =>
  TRAILERS.reduce(stripFence, markdown).trimEnd()
