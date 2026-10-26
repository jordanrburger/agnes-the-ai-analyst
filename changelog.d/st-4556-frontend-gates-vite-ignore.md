### Internal
- The Frontend gates scoper no longer runs every gate because of an `import(/* @vite-ignore */ ...)`: Vite does not bundle such an import, so it adds no module to the page dependency graph. Other runtime-computed imports still run everything.
