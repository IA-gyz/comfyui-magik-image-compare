# Magik Image Compare

Extract this folder into ComfyUI/custom_nodes/, restart ComfyUI, then refresh the browser.
Find the nodes under **Magik/Image/Display**.

Two interactive, frontend-driven comparison output nodes (no outputs to wire).
**Magik Image Compare** takes two IMAGE inputs (`image1`, `image2`) and shows
them side by side in the node; **Magik Multi Compare** takes up to 10 inputs
(`image1`/`image2` required, `image3`–`image10` optional, each slot revealed
as the previous one is connected) and lets you pick any two to view. Run the
workflow once, then drive everything client-side.

- Five view modes (buttons in the node header): Left Right / Right Left /
  Up Down split views — hovering the image wipes between the two; Overlay —
  drag the slider (or scroll-wheel) to fade between them; Difference —
  highlights the pixels that differ.
- Editable text labels overlaid on each side (click the label boxes to edit;
  default "image 1" / "image 2"), an eye icon to hide/show them, and a
  toggle to view one image alone. Mode, labels, opacity and selection
  persist with the saved workflow.
- Image Compare batches: pairs frames up to the shorter batch length (the
  rest are ignored, with a console note); a Frame stepper pages through
  matched frames, and a Frame/Mosaic toggle switches to a contact-sheet
  mosaic comparing the full batches at once.
- Multi Compare saves one preview per connected slot every run (batches use
  frame 0 only), so switching the compared pair in the numbered picker grid
  is instant and never re-queues the workflow.
- Previews are PNGs written to ComfyUI's temp directory, GPU-downscaled first
  when either side exceeds 2048 px; each node instance deletes its own temp
  files at the start of its next run (files orphaned by a ComfyUI restart in
  between are not tracked).

No extra dependencies (numpy/Pillow/torch are part of ComfyUI).
