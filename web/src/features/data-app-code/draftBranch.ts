const RESERVED_BRANCHES = new Set(['main', 'agnes-live'])

export function draftBranchFor(email: string): string {
  const local = email.split('@')[0] ?? ''
  const cleaned = local
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 20)
    .replace(/-+$/g, '')
  const name = cleaned || 'draft'
  return RESERVED_BRANCHES.has(name) ? `${name}-draft` : name
}

export function isMyDraftBranch(branch: string | null | undefined, email: string): boolean {
  if (!branch) return false
  const mine = draftBranchFor(email)
  return branch === mine || (branch.startsWith(mine) && /^-[2-9]$/.test(branch.slice(mine.length)))
}
