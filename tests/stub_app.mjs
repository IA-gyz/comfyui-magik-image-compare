// Minimal stand-in for ComfyUI's /scripts/app.js so the DOM-free parts of
// magik_compare_core.js can be imported under Node. Only what the core module
// touches at import time or inside the tested functions is provided; anything
// else it uses (app.canvas, graph_mouse) is accessed defensively via
// optional chaining and stays null.
export const app = {
  registerExtension() {},
  canvas: null,
  graph_mouse: null,
};