import type { Plugin } from 'vite'

const LEAVE = /(?:window\.)?location\.(?:assign|replace)\(/g
const RELOAD = /(?:window\.)?location\.reload\(/g
const HREF_ASSIGNMENT = /(?:window\.)?location\.href\s*=(?!=)\s*([^\n;]+)/g

export const rewriteLocation = (code: string) =>
  code
    .replace(LEAVE, 'window.agnesPrototypeLeave(')
    .replace(RELOAD, 'window.agnesPrototypeReload(')
    .replace(HREF_ASSIGNMENT, 'window.agnesPrototypeLeave($1)')

export const leaveInPlace = (): Plugin => ({
  name: 'agnes-prototype-leave-in-place',
  enforce: 'pre',
  transform(code, id) {
    const ownCode = id.includes('/web/src/') && !id.includes('/node_modules/')
    const router = /\/node_modules\/@tanstack\/(?:router-core|react-router)\//.test(id)
    if ((!ownCode && !router) || id.includes('/prototype-artifact/')) return null
    const next = rewriteLocation(code)
    return next === code ? null : { code: next, map: null }
  },
})
