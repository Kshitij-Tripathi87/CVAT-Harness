# PandaSet 002 • parked car occlusion and camera exit

**Acceptance failed.** On this sequence, the local RGB baseline never established an ID on the selected car. Same-car recovery was unverified and stopping the same track at exit was unscorable.

## Evaluation boundary

The test used the 80 original left-camera images from sequence 002 and the paired LiDAR sweeps. The selected subject was the grey hatchback parked opposite the camera near the warehouse doors (frame 0 centre near x=640, y=680 at native resolution). The subject and scoring windows were selected from RGB imagery. No prior PandaSet 001 seeds or corrections were used.

The tested revision was `dafb382bdaed9217832872986e80e0323a7ba304f65f88bd315b23f39d06facd`. The local experimental pipeline used its existing blob detector, VirtualSam and Tracker, one allowed label (car), 960×540 BGR frames and the default clear_eo configuration. A single label allows every retained blob to take that label. It does not demonstrate semantic classification. This pipeline has no LiDAR input. Predictions were frozen before loading the reference cuboids. No seed, appearance correction, exit flag or interim reference was supplied.

The scorer then projected the reference cuboid for UUID `b113987c-bde4-43b3-b7f2-8a9a80318ae2` into the camera using its pose and intrinsics. Raw LiDAR points were counted inside the corresponding 3D cuboid. Camera frames and LiDAR sweeps were paired by native index, with a maximum timestamp difference of 81.25 ms.

## Results

| Measurement | Result |
| --- | --- |
| Clear frames before full occlusion, 16–22 inclusive | 0/7 matched, mean best box IoU 0.0168 |
| Fully hidden on RGB, frame 28 | 0 LiDAR points inside the selected cuboid on that sweep |
| Clear frames after occlusion, 31–42 inclusive | 0/12 matched, mean best box IoU 0.0195 |
| First frame entirely outside left camera | 63, followed through frame 79 |
| Exit of the predicted track | Unscorable because no pre-occlusion ID matched |
| All scene proposals | 6,311 boxes and 924 distinct proposed IDs |

For each clear frame the score is the highest IoU between any predicted box and the clipped reference projection. The match threshold is 0.50. The pre-occlusion ID is the ID with the most qualifying frames, breaking ties by summed IoU then lexical ID. Recovery requires that ID on the first clear scored frame after the gap. Exit scoring counts frames where that ID still emits a box after the reference leaves the camera. An undefined ID makes the count unavailable. A count of zero would misstate this run.

## Local replay

From the repository root, install the [local CPU dependencies](../local-cpu-review.md) and supply the licensed camera folder. The replay accepts only the original camera images and writes a new predictions file. The revision argument records which inference code was tested.

```text
python -m eval.pandaset_002_replay /path/to/002/camera/left_camera predictions.json --revision dafb382bdaed9217832872986e80e0323a7ba304f65f88bd315b23f39d06facd
```

The evaluation used Python 3.12, NumPy 2.3.5, OpenCV 4.12.0 and two OpenCV threads. Frozen prediction SHA-256: `f51ff1374240aeeef5473b199e25b25c6e19f37e681d38363de146dc2a06b46f`. Each input JPEG digest is in the predictions file. No annotation writes or live CVAT connection were used.

Data credit: [PandaSet by Hesai and Scale AI](https://pandaset.org/), CC BY 4.0 with additional PandaSet Dataset Terms. Images and sweeps are obtained separately under the applicable terms.
