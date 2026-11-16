declare module 'virtual:route-skeleton-kinds' {
  const kinds: Record<
    string,
    'page' | 'index' | 'detail' | 'form' | 'prose' | 'prose-nav' | 'builder' | 'settings' | 'inbox'
  >
  export default kinds
}
