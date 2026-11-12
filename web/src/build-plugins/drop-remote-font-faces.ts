import type { AtRule, Plugin as PostcssPlugin } from 'postcss'

const DESIGN_PACKAGE = '@keboola/design'
const REMOTE_URL = /url\(\s*['"]?(https?:)?\/\//i

export function hasRemoteSource(fontFace: AtRule): boolean {
  let remote = false
  fontFace.walkDecls('src', (decl) => {
    if (REMOTE_URL.test(decl.value)) remote = true
  })
  return remote
}

export function dropRemoteFontFacesPostcss(): PostcssPlugin {
  return {
    postcssPlugin: 'agnes-drop-remote-font-faces',
    AtRule: {
      'font-face'(atRule: AtRule) {
        if (!(atRule.source?.input?.file ?? '').includes(DESIGN_PACKAGE)) return
        if (hasRemoteSource(atRule)) atRule.remove()
      },
    },
  }
}
dropRemoteFontFacesPostcss.postcss = true
