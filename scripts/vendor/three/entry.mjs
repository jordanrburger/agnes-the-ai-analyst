// Entry point for the vendored Three.js bundle. Bundled by build.sh with
// esbuild into a single classic IIFE that assigns the global `THREE`.
//
// Deliberately excludes anything that needs the network or a Worker at
// runtime (loaders that fetch assets, DRACO/KTX2 decoders) — the artifacts
// reader host's CSP is `connect-src 'none'; worker-src 'none'`.
export * from "three";
export { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
export * as BufferGeometryUtils from "three/examples/jsm/utils/BufferGeometryUtils.js";
