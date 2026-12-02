export const CODE_KEY_ROOT = (slug: string) => ['data-app-code', slug] as const
export const CODE_TREE_KEY = (slug: string, ref: string | undefined, base: string | undefined) => [
  'data-app-code',
  slug,
  'tree',
  ref ?? '',
  base ?? '',
]
export const CODE_FILE_KEY = (slug: string, ref: string | undefined, path: string) => [
  'data-app-code',
  slug,
  'file',
  ref ?? '',
  path,
]
export const CODE_CHANGES_KEY = (
  slug: string,
  base: string | undefined,
  head: string | undefined,
) => ['data-app-code', slug, 'changes', base ?? '', head ?? '']
