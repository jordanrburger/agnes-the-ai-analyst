### Internal
- Marketplace and Cowork downloads (`/marketplace.zip`,
  `/marketplace/cowork/{name}.zip`) now emit one structured log line per
  return branch (404 not-found with the caller's grant-set size, 422 build
  rejection with the exceeded Cowork cap, 304 revalidation, and success with
  bytes served / build time), so a request that produced no file can be
  diagnosed from application logs alone. A Cowork package build over 2
  seconds also logs a WARNING with cache-hit status.
