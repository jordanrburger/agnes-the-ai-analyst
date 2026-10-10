import { createElement, type ComponentType } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer, type Plugin } from 'vite'

export const PAGE_SKELETON_FILE = 'page-skeleton.html'

export function pageSkeletonHtml(): Plugin {
  let root = process.cwd()
  return {
    name: 'agnes-page-skeleton',
    apply: 'build',
    configResolved(config) {
      root = config.root
    },
    async generateBundle() {
      const server = await createServer({
        configFile: false,
        root,
        logLevel: 'error',
        appType: 'custom',
        server: { middlewareMode: true, hmr: false, ws: false },
      })
      try {
        const module = (await server.ssrLoadModule('/src/patterns/PageSkeleton.tsx')) as {
          PageSkeleton: ComponentType
        }
        this.emitFile({
          type: 'asset',
          fileName: PAGE_SKELETON_FILE,
          source: renderToStaticMarkup(createElement(module.PageSkeleton)),
        })
      } finally {
        await server.close()
      }
    },
  }
}
