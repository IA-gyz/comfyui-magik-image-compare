/**
 * Unit tests for the pure logic of js/magik_compare_core.js: geometry layout,
 * state persistence helpers, URL building, and cursor/tooltip hit-testing.
 *
 * Run from the pack directory (Node >= 20.6, stdlib node:test — no installs):
 *
 *     node tests/test_compare_core.mjs
 *
 * The ComfyUI frontend import "/scripts/app.js" is redirected to
 * tests/stub_app.mjs by tests/stub_loader.mjs (registered below), so the core
 * module loads under Node. Only the DOM-free parts of the core are covered —
 * the canvas/DOM rendering lifecycle, label editing, and the tooltip div need
 * a real browser + ComfyUI frontend and are not unit-tested here.
 */
import { test } from "node:test";
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { resolve } from "./stub_loader.mjs";

// Prefer the synchronous in-thread hooks API (Node >= 22.15 / 23.5); fall back
// to the async loader for older Node versions that only have module.register().
if (typeof registerHooks === "function") {
  registerHooks({ resolve });
} else {
  const { register } = await import("node:module");
  register("./stub_loader.mjs", import.meta.url);
}

// isVueNodes() reads window.LiteGraph?.vueNodesMode; provide an empty window
// so the module behaves like classic (non-Vue) LiteGraph mode by default.
globalThis.window = globalThis.window || {};

const Core = await import("../js/magik_compare_core.js");

const W = 537; // a width where canvas-mode rowLayout hits the BTN_W cap

function fakeNode(overrides = {}) {
  const node = {};
  Core.initBaseInstanceFields(node);
  Object.assign(node, overrides);
  return node;
}

// ── geometry ──

test("buildGeometry default layout constants", () => {
  const g = Core.buildGeometry();
  assert.equal(g.SLOT_0_Y, 6);
  assert.equal(g.SLOT_1_Y, 26);
  assert.equal(g.EYE_X, Core.LABEL_X + Core.LABEL_W + 6);
  assert.equal(g.MODE_ROW_Y, 50); // 26 + 16 + 8
  assert.equal(g.HINT_ROW_Y, 72); // 50 + 18 + 4
  assert.equal(g.IMG_Y, 96); // 72 + 18 + 6
  assert.equal(g.INIT_W, 440);
  assert.equal(g.INIT_H, 440 + 96);
  assert.equal(g.MIN_W, 180 + Core.BTN_W * 6 + Core.BTN_GAP * 5 + 6);
  assert.equal(g.MIN_H, 96 + 100);
});

test("geometry offsets push exactly the rows they own", () => {
  const base = Core.buildGeometry();
  const top = Core.buildGeometry({ topOffset: 40 });
  const header = Core.buildGeometry({ headerExtra: 30 });
  const row = Core.buildGeometry({ rowExtra: 22 });

  for (const key of ["SLOT_0_Y", "SLOT_1_Y", "EYE_Y", "MODE_ROW_Y", "HINT_ROW_Y", "IMG_Y", "MIN_H"]) {
    assert.equal(top[key], base[key] + 40, key);
  }
  assert.equal(header.SLOT_0_Y, base.SLOT_0_Y);
  assert.equal(header.MODE_ROW_Y, base.MODE_ROW_Y + 30);
  assert.equal(header.HINT_ROW_Y, base.HINT_ROW_Y + 30);
  assert.equal(row.SLOT_0_Y, base.SLOT_0_Y);
  assert.equal(row.MODE_ROW_Y, base.MODE_ROW_Y);
  assert.equal(row.HINT_ROW_Y, base.HINT_ROW_Y + 22);
});

test("rowLayout canvas mode pads for the socket column and caps button width", () => {
  const L = Core.rowLayout(W);
  assert.equal(L.leftPad, 100);
  assert.equal(L.gap, Core.BTN_GAP);
  assert.equal(L.bw, Core.BTN_W); // 69px would fit, capped at BTN_W
  assert.equal(Core.rowLayout(200).bw, 30); // floors at 30 when too narrow
});

test("rowLayout vue mode uses tight padding and no cap", () => {
  globalThis.window = { LiteGraph: { vueNodesMode: true } };
  try {
    assert.ok(Core.isVueNodes());
    const L = Core.rowLayout(440);
    assert.equal(L.leftPad, 12);
    assert.equal(L.bw, Math.floor((440 - 24 - Core.BTN_GAP * 5) / 6));
  } finally {
    globalThis.window = {};
  }
});

test("row rects line up left-to-right with consistent spacing", () => {
  const g = Core.buildGeometry();
  const L = Core.rowLayout(W);
  const show = Core.showRect(W, g);
  assert.equal(show.x, L.leftPad);
  assert.equal(show.y, g.MODE_ROW_Y);
  assert.equal(show.h, Core.BTN_H);
  for (let i = 0; i < 5; i++) {
    const r = Core.modeRect(W, i, g);
    assert.equal(r.x, L.leftPad + (i + 1) * (L.bw + L.gap));
    assert.equal(r.y, g.MODE_ROW_Y);
    assert.equal(r.h, Core.BTN_H);
  }
  const hint = Core.hintRect(W, g);
  assert.equal(hint.x, L.leftPad);
  assert.equal(hint.w, L.bw * 6 + L.gap * 5);
  assert.equal(hint.y, g.HINT_ROW_Y);
});

test("slider track stays inside the hint row with a sane width", () => {
  const g = Core.buildGeometry();
  const hint = Core.hintRect(W, g);
  const s = Core.sliderGeo(W, g);
  assert.equal(s.trackX, hint.x + Core.SLIDER_PAD);
  assert.equal(s.trackW, hint.w - Core.SLIDER_PAD - 36);
  assert.ok(s.trackW >= 20);
  assert.ok(s.trackX + s.trackW <= hint.x + hint.w);
});

test("label rects stack on the two slot rows and the eye sits beside them", () => {
  const g = Core.buildGeometry();
  const l0 = Core.labelRectForSlot(0, g);
  const l1 = Core.labelRectForSlot(1, g);
  assert.deepEqual([l0.x, l0.y, l0.w, l0.h],
    [Core.LABEL_X, g.SLOT_0_Y, Core.LABEL_W, Core.LABEL_H]);
  assert.equal(l1.y, g.SLOT_1_Y);
  const eye = Core.eyeRect(g);
  assert.equal(eye.x, g.EYE_X);
  assert.equal(eye.w, Core.EYE_SIZE);
  assert.equal(eye.h, Core.EYE_SIZE);
});

test("inside() hit-tests rectangle bounds inclusively", () => {
  const r = { x: 10, y: 20, w: 30, h: 40 };
  assert.ok(Core.inside([10, 20], r)); // top-left corner
  assert.ok(Core.inside([40, 60], r)); // bottom-right corner
  assert.ok(!Core.inside([9, 20], r));
  assert.ok(!Core.inside([41, 60], r));
  assert.ok(!Core.inside([20, 19], r));
  assert.ok(!Core.inside([20, 61], r));
});

test("mediaW/mediaH read img and canvas dimensions, tolerating null", () => {
  assert.equal(Core.mediaW({ naturalWidth: 64, width: 8 }), 64);
  assert.equal(Core.mediaH({ naturalHeight: 0, height: 48 }), 48); // 0 is falsy -> width
  assert.equal(Core.mediaW(null), 0);
  assert.equal(Core.mediaH(undefined), 0);
});

// ── state persistence helpers ──

test("initBaseInstanceFields sets the documented defaults", () => {
  const node = {};
  Core.initBaseInstanceFields(node);
  assert.equal(node._cmpMode, 0);
  assert.equal(node._cmpShowWhich, 0);
  assert.equal(node._cmpSplitX, 0);
  assert.equal(node._cmpSplitY, 0);
  assert.equal(node._cmpOpacity, 0.5);
  assert.equal(node._cmpImg1, null);
  assert.equal(node._cmpImg2, null);
  assert.equal(node._cmpLabel1, "image 1");
  assert.equal(node._cmpLabel2, "image 2");
  assert.equal(node._cmpShowLabels, true);
});

test("base state fields survive a save/restore round trip", () => {
  const node = fakeNode({
    _cmpMode: 4, _cmpShowWhich: 2, _cmpOpacity: 0.25,
    _cmpLabel1: "before", _cmpLabel2: "after", _cmpShowLabels: false,
  });
  const saved = Core.baseStateFields(node);
  const restored = {};
  Core.applyBaseStateFields(restored, saved);
  assert.deepEqual(Core.baseStateFields(restored), saved);
});

test("applyBaseStateFields ignores malformed values but accepts numbers", () => {
  const node = fakeNode();
  Core.applyBaseStateFields(node, {
    mode: "3", opacity: "0.5", label1: "", showLabels: "yes", showWhich: 7,
  });
  assert.equal(node._cmpMode, 0);
  assert.equal(node._cmpOpacity, 0.5);
  assert.equal(node._cmpLabel1, "image 1");
  assert.equal(node._cmpShowLabels, true);
  assert.equal(node._cmpShowWhich, 7);
});

// ── URL building ──

test("buildCmpUrl encodes metadata and cache-busts", () => {
  const url = Core.buildCmpUrl({ filename: "a b&c.png", subfolder: "sub dir", type: "temp" });
  assert.ok(url.startsWith("/view?"));
  assert.ok(url.includes("filename=a%20b%26c.png"));
  assert.ok(url.includes("type=temp"));
  assert.ok(url.includes("subfolder=sub%20dir"));
  assert.match(url, /&t=\d+$/);
});

// ── cursor / tooltip hit-testing ──

test("cmpCursorBase reports pointers for controls and resize cursors over the image", () => {
  const g = Core.buildGeometry();
  const L = Core.rowLayout(W);
  const node = fakeNode({ _cmpImg1: { width: 10, height: 10 } });
  assert.equal(Core.cmpCursorBase(node, L.leftPad + 5, g.MODE_ROW_Y + 5, W, 400, g), "pointer");
  assert.equal(Core.cmpCursorBase(node, Core.LABEL_X + 5, g.SLOT_0_Y + 5, W, 400, g), "text");
  assert.equal(Core.cmpCursorBase(node, g.EYE_X + 5, g.EYE_Y + 5, W, 400, g), "pointer");
  node._cmpMode = 0; // horizontal wipe
  assert.equal(Core.cmpCursorBase(node, W / 2, g.IMG_Y + 50, W, 400, g), "ew-resize");
  node._cmpMode = 2; // vertical wipe
  assert.equal(Core.cmpCursorBase(node, W / 2, g.IMG_Y + 50, W, 400, g), "ns-resize");
  // No images loaded yet -> no resize cursor over the image area.
  assert.equal(Core.cmpCursorBase(fakeNode(), W / 2, g.IMG_Y + 50, W, 400, g), null);
});

test("cmpTooltipForBase explains controls and the label eye toggle", () => {
  const g = Core.buildGeometry();
  const L = Core.rowLayout(W);
  const node = fakeNode();
  assert.equal(
    Core.cmpTooltipForBase(node, Core.LABEL_X + 5, g.SLOT_0_Y + 5, W, g),
    "Click to edit label for image 1.");
  assert.equal(
    Core.cmpTooltipForBase(node, g.EYE_X + 5, g.EYE_Y + 5, W, g),
    "Hide all label overlays.");
  node._cmpShowLabels = false;
  assert.equal(
    Core.cmpTooltipForBase(node, g.EYE_X + 5, g.EYE_Y + 5, W, g),
    "Show all label overlays.");
  assert.equal(
    Core.cmpTooltipForBase(node, L.leftPad + L.bw + L.gap + 5, g.MODE_ROW_Y + 5, W, g),
    Core.MODE_TIPS[0]); // first mode button
  assert.equal(Core.cmpTooltipForBase(node, W / 2, g.IMG_Y + 50, W, g), "");
});

test("five view modes with matching hints and tips", () => {
  assert.equal(Core.MODES.length, 5);
  assert.equal(Core.MODE_HINTS.length, 5);
  assert.equal(Core.MODE_TIPS.length, 5);
});