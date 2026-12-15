"""Unit tests for comfyui-magik-image-compare (MagikImageCompare + MagikMultiCompare).

Run in the isolated dev environment only (never against production):

    .dev-comfyui/dev-venv/bin/python comfyui-magik-image-compare/tests/test_magik_image_compare.py

(run from the workspace root; stdlib unittest, no pytest required)

Environment notes:
- The pack only uses ``folder_paths``, ``comfy_api.latest`` (io/ui) and
  torch/numpy/Pillow, all present in the dev environment (ComfyUI 0.47.1,
  CPU-only torch). No stubs are needed; the real modules are used.
- ``folder_paths``' temp directory is redirected to a per-test temporary
  directory via ``set_temp_directory`` and restored afterwards, so nothing is
  written outside the temp dir and production paths are never touched.

Coverage:
- Registration (``comfy_entrypoint`` / extension API) and ``WEB_DIRECTORY``.
- Schema structure for both nodes: ids, display names, category, required vs
  optional inputs, hidden ``unique_id``, empty outputs.
- Shared helpers (``magik_compare_shared``): ``random_suffix``,
  ``save_preview_frame`` (exact pixels, [0,1] clipping, CPU downscale path and
  aspect handling), ``PreviewFileTracker`` lifecycle, ``get_tracker`` keying.
- End-to-end ``execute()`` on CPU: the Image Compare contiguous
  side1-then-side2 file/naming/order contract and uneven-batch pairing with
  its console note; the Multi Compare ``_slotN`` tags with slot gaps, the
  frame-0-only batch rule, None-optional skipping; temp-file cleanup on
  re-run for the same ``unique_id`` and isolation between instances; the
  2048 px downscale through the save path; the SavedImages/SavedResult UI
  payload contract.

Not covered here: the frontend (``js/``). The pure geometry/state helpers are
covered by ``tests/test_compare_core.mjs``; the canvas/DOM rendering
lifecycle needs a real browser + ComfyUI frontend and is not unit-tested.
"""

import asyncio
import importlib
import os
import re
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PACK_DIR = TESTS_DIR.parent
WORKSPACE = PACK_DIR.parent

DEV_COMFY = WORKSPACE / ".dev-comfyui" / "ComfyUI"
for _p in (str(WORKSPACE), str(DEV_COMFY)):
    if Path(_p).is_dir() and _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np  # noqa: E402
import torch  # noqa: E402  (real torch from the dev venv)
import folder_paths  # noqa: E402

# --- import the real pack (hyphenated name requires importlib) --------------

pkg = importlib.import_module("comfyui-magik-image-compare")
shared = sys.modules["comfyui-magik-image-compare.magik_compare_shared"]
ic = sys.modules["comfyui-magik-image-compare.magik_image_compare"]
mc = sys.modules["comfyui-magik-image-compare.magik_multi_compare"]
N = ic.MagikImageCompare
M = mc.MagikMultiCompare

from comfy_api.latest import io  # noqa: E402  (real module)
from PIL import Image  # noqa: E402


def const_frames(n, value, h=8, w=12, c=3):
    """Deterministic [n, H, W, C] batch filled with a constant value."""
    return torch.full((n, h, w, c), float(value))


# --- base with per-test isolation --------------------------------------------

class CompareTestBase(unittest.TestCase):
    """Fresh temp dir + unique ComfyUI temp-directory redirect per test.

    Each test also gets its own ``unique_id`` so the module-level tracker
    store (keyed by unique_id, like the real executor's per-node identity)
    never leaks state between tests.
    """

    _uid_counter = 0

    def setUp(self):
        type(self)._uid_counter += 1
        self.uid = f"unittest{type(self)._uid_counter}_{self.id().split('.')[-1]}"
        self._tmp = tempfile.TemporaryDirectory(prefix="magik_cmp_test_")
        self._old_temp = folder_paths.get_temp_directory()
        folder_paths.set_temp_directory(self._tmp.name)
        # The executor normally fills this in; execute() only reads unique_id.
        N.hidden = types.SimpleNamespace(unique_id=self.uid)
        M.hidden = types.SimpleNamespace(unique_id=self.uid)

    def tearDown(self):
        folder_paths.set_temp_directory(self._old_temp)
        self._tmp.cleanup()
        shared._trackers.pop(self.uid, None)

    def temp_files(self, prefix):
        """Full paths of preview files in the test temp dir for one node instance."""
        pat = re.compile(rf"^{re.escape(prefix + self.uid)}_\d{{5}}_")
        return sorted(os.path.join(self._tmp.name, p)
                      for p in os.listdir(self._tmp.name) if pat.match(p))

    def parsed_previews(self, prefix):
        """[(counter, tag), ...] for files like <prefix>_<uid>_00001_side1_0.png."""
        out = []
        pat = re.compile(rf"^{re.escape(prefix + self.uid)}_(\d{{5}})_(.+)\.png$")
        for name in self.temp_files(prefix):
            m = pat.match(os.path.basename(name))
            out.append((int(m.group(1)), m.group(2)))
        return out


class RegistrationTests(unittest.TestCase):
    def test_comfy_entrypoint_returns_extension(self):
        ext = asyncio.run(pkg.comfy_entrypoint())
        self.assertIsInstance(ext, pkg.MagikCompareExtension)

    def test_node_list_contains_both_compare_nodes(self):
        ext = asyncio.run(pkg.comfy_entrypoint())
        self.assertEqual(asyncio.run(ext.get_node_list()), [N, M])

    def test_web_directory_points_at_existing_js_dir(self):
        self.assertEqual(pkg.WEB_DIRECTORY, "./js")
        self.assertTrue((PACK_DIR / "js").is_dir())


class SchemaTests(unittest.TestCase):
    def test_image_compare_schema(self):
        s = N.define_schema()
        self.assertEqual(s.node_id, "Magik.ImageCompare")
        self.assertEqual(s.display_name, "Magik Image Compare")
        self.assertEqual(s.category, "Magik/Image/Display")
        self.assertTrue(s.is_output_node)
        self.assertEqual([i.id for i in s.inputs], ["image1", "image2"])
        self.assertTrue(all(not i.optional for i in s.inputs))
        self.assertEqual(s.outputs, [])
        self.assertEqual(s.hidden, [io.Hidden.unique_id])

    def test_multi_compare_schema(self):
        s = M.define_schema()
        self.assertEqual(s.node_id, "Magik.MultiCompare")
        self.assertEqual(s.display_name, "Magik Multi Compare")
        self.assertEqual(s.category, "Magik/Image/Display")
        self.assertTrue(s.is_output_node)
        self.assertEqual([i.id for i in s.inputs],
                         [f"image{i}" for i in range(1, 11)])
        for i in s.inputs:
            want_optional = int(i.id[len("image"):]) >= 3
            self.assertEqual(i.optional, want_optional, i.id)
            self.assertTrue(i.tooltip, i.id)
        self.assertEqual(s.outputs, [])
        self.assertEqual(s.hidden, [io.Hidden.unique_id])


# --- shared helpers -----------------------------------------------------------

class RandomSuffixTests(unittest.TestCase):
    def test_default_length_and_charset(self):
        s = shared.random_suffix()
        self.assertEqual(len(s), 5)
        self.assertTrue(s.isalpha() and s.islower())

    def test_custom_length_and_not_constant(self):
        self.assertEqual(len(shared.random_suffix(9)), 9)
        self.assertNotEqual(shared.random_suffix(), shared.random_suffix())


class SavePreviewFrameTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="magik_cmp_save_")
        self.addCleanup(self._tmp.cleanup)

    def _path(self, name="frame.png"):
        return os.path.join(self._tmp.name, name)

    def test_small_frame_saved_without_resizing_and_values_scaled(self):
        t = torch.zeros(2, 3, 3)
        t[0, 0, 0] = 0.0
        t[1, 2, 2] = 1.0
        t[0, 1, 1] = 0.5
        p = shared.save_preview_frame(t, self._path())
        self.assertEqual(p, self._path())
        with Image.open(p) as im:
            self.assertEqual(im.size, (3, 2))  # PIL size is (W, H)
            arr = np.asarray(im)
        self.assertEqual(arr.shape, (2, 3, 3))
        self.assertEqual(arr[0, 0, 0], 0)
        self.assertEqual(arr[1, 2, 2], 255)
        self.assertEqual(arr[0, 1, 1], 127)  # 255 * 0.5 truncated to uint8

    def test_values_outside_unit_range_are_clipped(self):
        frame = torch.zeros(2, 2, 3)
        frame[0, 0] = -0.5
        frame[1, 1] = 1.5
        with Image.open(shared.save_preview_frame(frame, self._path())) as im:
            arr = np.asarray(im)
        self.assertEqual(arr[0, 0, 0], 0)
        self.assertEqual(arr[1, 1, 0], 255)

    def test_landscape_frame_downscaled_to_max_dim_preserving_aspect(self):
        t = torch.full((1300, 2600, 3), 0.5)  # H=1300, W=2600
        with Image.open(shared.save_preview_frame(t, self._path())) as im:
            self.assertEqual(im.size, (2048, 1024))  # (W, H), aspect 2:1 kept

    def test_portrait_frame_downscaled_to_max_dim_preserving_aspect(self):
        t = torch.full((2600, 1300, 3), 0.5)  # H=2600, W=1300
        with Image.open(shared.save_preview_frame(t, self._path())) as im:
            self.assertEqual(im.size, (1024, 2048))  # (W, H), aspect 1:2 kept

    def test_custom_max_dim(self):
        t = torch.full((100, 100, 3), 1.0)
        with Image.open(shared.save_preview_frame(t, self._path(), max_dim=50)) as im:
            self.assertEqual(im.size, (50, 50))

    def test_frame_at_exactly_max_dim_is_untouched(self):
        t = torch.full((2048, 2048, 3), 1.0)
        with Image.open(shared.save_preview_frame(t, self._path())) as im:
            self.assertEqual(im.size, (2048, 2048))


class PreviewFileTrackerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="magik_cmp_track_")
        self.addCleanup(self._tmp.cleanup)
        self.tracker = shared.PreviewFileTracker()

    def _make(self, name):
        p = os.path.join(self._tmp.name, name)
        Path(p).write_bytes(b"x")
        return p

    def test_cleanup_removes_tracked_files(self):
        a, b = self._make("a.png"), self._make("b.png")
        self.tracker.track(a)
        self.tracker.track(b)
        self.tracker.cleanup()
        self.assertFalse(os.path.exists(a))
        self.assertFalse(os.path.exists(b))

    def test_cleanup_is_idempotent_and_ignores_missing_files(self):
        a = self._make("a.png")
        self.tracker.track(a)
        self.tracker.track(os.path.join(self._tmp.name, "gone.png"))
        self.tracker.cleanup()
        self.tracker.cleanup()  # second pass must not raise

    def test_untracked_files_survive(self):
        keep = self._make("keep.png")
        self.tracker.cleanup()
        self.assertTrue(os.path.exists(keep))


class GetTrackerTests(unittest.TestCase):
    def tearDown(self):
        for key in ("tracker_a", "tracker_b"):
            shared._trackers.pop(key, None)

    def test_same_unique_id_returns_same_tracker(self):
        self.assertIs(shared.get_tracker("tracker_a"), shared.get_tracker("tracker_a"))

    def test_different_unique_ids_get_separate_trackers(self):
        self.assertIsNot(shared.get_tracker("tracker_a"), shared.get_tracker("tracker_b"))


# --- Magik Image Compare execute() --------------------------------------------

COMPARE_PREFIX = "magik_compare_"


class ImageCompareExecuteTests(CompareTestBase):
    def run_node(self, img1, img2):
        buf = StringIO()
        with redirect_stdout(buf):
            out = N.execute(img1, img2)
        return out, buf.getvalue()

    def test_single_frame_pair_contract(self):
        out, log = self.run_node(const_frames(1, 1.0), const_frames(1, 0.0))
        self.assertEqual(out.args, ())
        self.assertEqual(log, "")  # equal batches: no console note
        previews = self.parsed_previews(COMPARE_PREFIX)
        # Contiguous block: side1's frames first, then side2's; counter from 1.
        self.assertEqual(previews, [(1, "side1_0"), (2, "side2_0")])
        files = self.temp_files(COMPARE_PREFIX)
        self.assertEqual([os.path.basename(p) for p in files],
                         [f"magik_compare_{self.uid}_00001_side1_0.png",
                          f"magik_compare_{self.uid}_00002_side2_0.png"])

    def test_ui_payload_contract(self):
        out, _ = self.run_node(const_frames(1, 1.0), const_frames(1, 0.0))
        results = out.ui.results
        self.assertEqual(len(results), 2)
        for r in results:
            self.assertEqual(r.subfolder, "")
            self.assertEqual(r.type, io.FolderType.temp)
            self.assertEqual(r["type"], "temp")
            self.assertTrue(os.path.isfile(os.path.join(self._tmp.name, r.filename)))
        self.assertEqual(out.ui.as_dict(), {"images": results})

    def test_saved_pixels_match_inputs(self):
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0))
        side1 = self.temp_files(COMPARE_PREFIX)[0]
        # sorted(): "..._00001_side1_0.png" < "..._00002_side2_0.png"
        with Image.open(side1) as im:
            self.assertEqual(int(np.asarray(im).min()), 255)
        with Image.open(self.temp_files(COMPARE_PREFIX)[1]) as im:
            self.assertEqual(int(np.asarray(im).max()), 0)

    def test_uneven_batches_pair_to_min_length_with_console_note(self):
        out, log = self.run_node(const_frames(3, 1.0), const_frames(2, 0.0))
        self.assertIn("comparing the first 2 paired frame(s)", log)
        previews = self.parsed_previews(COMPARE_PREFIX)
        self.assertEqual([tag for _, tag in previews],
                         ["side1_0", "side1_1", "side2_0", "side2_1"])
        self.assertEqual([counter for counter, _ in previews], [1, 2, 3, 4])

    def test_rerun_same_node_instance_replaces_previous_files(self):
        _, _ = self.run_node(const_frames(2, 1.0), const_frames(2, 0.0))
        first_run = sorted(os.path.basename(p) for p in self.temp_files(COMPARE_PREFIX))
        self.assertEqual(len(first_run), 4)
        _, _ = self.run_node(const_frames(2, 1.0), const_frames(2, 0.0))
        # Old files were deleted before the new ones were written, so the
        # save-path counter restarts and the file set is identical.
        second_run = sorted(os.path.basename(p) for p in self.temp_files(COMPARE_PREFIX))
        self.assertEqual(second_run, first_run)

    def test_different_node_instances_do_not_delete_each_others_files(self):
        other_uid = self.uid + "_other"
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0))
        first_uid_files = set(self.temp_files(COMPARE_PREFIX))
        N.hidden = types.SimpleNamespace(unique_id=other_uid)
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0))
        # Both instances' previews coexist: 2 files each.
        all_compare_files = [p for p in os.listdir(self._tmp.name)
                             if p.startswith(COMPARE_PREFIX)]
        self.assertEqual(len(all_compare_files), 4)
        self.assertTrue(first_uid_files.issubset(
            {os.path.join(self._tmp.name, p) for p in all_compare_files}))
        shared._trackers.pop(other_uid, None)

    def test_large_frame_downscaled_through_execute(self):
        self.run_node(const_frames(1, 0.5, h=1300, w=2600), const_frames(1, 0.5, h=1300, w=2600))
        for p in self.temp_files(COMPARE_PREFIX):
            with Image.open(p) as im:
                self.assertEqual(im.size, (2048, 1024))


# --- Magik Multi Compare execute() --------------------------------------------

MULTI_PREFIX = "magik_multicmp_"


class MultiCompareExecuteTests(CompareTestBase):
    def run_node(self, img1, img2, **optional):
        buf = StringIO()
        with redirect_stdout(buf):
            out = M.execute(img1, img2, **optional)
        return out, buf.getvalue()

    def test_two_inputs_tagged_by_slot(self):
        out, log = self.run_node(const_frames(1, 1.0), const_frames(1, 0.0))
        self.assertEqual(log, "")
        self.assertEqual(self.parsed_previews(MULTI_PREFIX),
                         [(1, "slot1"), (2, "slot2")])
        self.assertEqual(len(out.ui.results), 2)

    def test_slot_gaps_are_tagged_by_actual_slot_number(self):
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0),
                      image5=const_frames(1, 0.5))
        self.assertEqual([tag for _, tag in self.parsed_previews(MULTI_PREFIX)],
                         ["slot1", "slot2", "slot5"])

    def test_none_optional_inputs_are_skipped(self):
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0), image3=None)
        self.assertEqual([tag for _, tag in self.parsed_previews(MULTI_PREFIX)],
                         ["slot1", "slot2"])

    def test_all_ten_slots(self):
        optional = {f"image{i}": const_frames(1, 0.25) for i in range(3, 11)}
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0), **optional)
        self.assertEqual([tag for _, tag in self.parsed_previews(MULTI_PREFIX)],
                         [f"slot{i}" for i in range(1, 11)])

    def test_batch_uses_frame_zero_and_logs_a_note(self):
        img1 = torch.stack([const_frames(1, 1.0)[0], const_frames(1, 0.0)[0]])
        _, log = self.run_node(img1, const_frames(1, 0.0))
        self.assertIn("slot(s) 1 have more than one frame", log)
        self.assertIn("only the first frame of each is used", log)
        slot1_path = [p for p in self.temp_files(MULTI_PREFIX) if "slot1" in p][0]
        with Image.open(slot1_path) as im:
            self.assertEqual(int(np.asarray(im).min()), 255)  # frame 0, not frame 1

    def test_rerun_same_node_instance_replaces_previous_files(self):
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0),
                      image3=const_frames(1, 0.5))
        first_run = sorted(os.path.basename(p) for p in self.temp_files(MULTI_PREFIX))
        self.assertEqual(len(first_run), 3)
        self.run_node(const_frames(1, 1.0), const_frames(1, 0.0),
                      image3=const_frames(1, 0.5))
        second_run = sorted(os.path.basename(p) for p in self.temp_files(MULTI_PREFIX))
        self.assertEqual(second_run, first_run)


if __name__ == "__main__":
    unittest.main(verbosity=2)