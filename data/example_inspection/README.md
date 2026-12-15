# Example data: in-situ image comparison (paper, section 6.4)

Example files of the layer-wise image comparison use case. The comparison itself (rendering a
reference image per layer from the G-code with Blender and comparing it with the camera image by a
defect detector) is **not part of this repository**; it runs in the digital twin of the factory
(geometric QA of the AI2SB project). This repository only stores, links and homogenizes its
inputs and results.

`job_000/` (3 layers of one real print):

| Path | Content | Origin |
|---|---|---|
| `observations/layer_*.jpg` | camera image of the physical layer (1280 x 720) | real capture, re-encoded as JPEG |
| `references/layer_*.jpg` | reference image rendered from the G-code (digital twin) | real render, re-encoded as JPEG |
| `annotated/layer_*.jpg` | detector overlay | real detector output |
| `detections.json` | detector output: defect type, confidence, bounding box per layer | real detector output; file paths reduced to relative paths |
| `poses/layer_*.pose.json` | camera pose relative to the build plate | camera centre from the real validation manifest; rotation reconstructed as look-at the bed centre |
| `captures/layer_*.capture.json` | capture record (layer, Z, camera, job) | **illustrative** values (timestamps, Z heights, printer and job id) |
| `camera_profile.json` | camera intrinsics (registers the camera as external sensor) | **illustrative** intrinsics of a RealSense D405 color stream |
| `labels/layer_00002.label.json` | reviewed image label incl. print success | **illustrative** label in the `mexdata.image_label` format |

The detections are qualitative predictions; the real captures carry no manual defect labels.
All JSON files follow the schemas in `mexdata/schemas/` and are checked at ingestion.
