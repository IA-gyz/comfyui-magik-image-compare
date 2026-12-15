// Node resolve hook: maps ComfyUI's frontend import "/scripts/app.js" onto
// stub_app.mjs so Node can load js/magik_compare_core.js. Registered by
// tests/test_compare_core.mjs via module.registerHooks() (or module.register()
// on older Node versions).
// NOTE: intentionally synchronous — the in-thread module.registerHooks() API
// (preferred by test_compare_core.mjs) does not accept promises.
export function resolve(specifier, context, nextResolve) {
  if (specifier === "/scripts/app.js") {
    return {
      url: new URL("./stub_app.mjs", import.meta.url).href,
      shortCircuit: true,
      format: "module",
    };
  }
  return nextResolve(specifier, context);
}