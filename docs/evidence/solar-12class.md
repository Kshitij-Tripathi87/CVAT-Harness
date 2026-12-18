# Solar inspection experiment

Source: Raptor Maps InfraredSolarModules (https://github.com/RaptorMaps/InfraredSolarModules), all 20,000 8-bit grayscale crops. This run evaluates image classification. Human-approved enterprise attributes and object tracking are outside its scope.

From a Python 3.12 venv with CPU torch, numpy, pillow and safetensors, run `python -m spikes.solar_multiclass /path/to/solar.zip runs/solar-12class`. Supply the original archive containing InfraredSolarModules/module_metadata.json. The output directory must be new. It contains metrics and the validation-selected model. The adjacent JSON records both confusion matrices, label order, and checkpoint digest.

Decoded pixel hashes group exact duplicates. Six pixel groups had conflicting labels and were excluded entirely. Farm and flight identifiers are unavailable, so correlated crops can span splits. 13,987 crops were used for training, 2,013 for checkpoint selection, and 3,972 for testing. Clean accuracy was 69.0% and macro-F1 was 0.469; blur plus JPEG reduced these to 64.9% and 0.386. Clean soiling recall was 14.9%. Keep outputs review-only.

The separate fixed-window display converter takes a single-channel unsigned 16-bit source and saves an 8-bit PNG and two SHA-256 digests to a new directory. Run `python -m spikes.thermal_display_copy raw.png derived/frame01 --low 100 --high 200` with the acquisition's display limits; the values here are only an example. The converter was tested on a known 16-bit ramp, independently of the solar model. Run `python -m pytest spikes/test_thermal_display_copy.py`.
