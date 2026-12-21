# PandaSet 003 paired-sensor review

The local review tool displays the front-camera image and an independent LiDAR top view on the same video frame. It reads the original JPEG, both LiDAR return streams, their native frame timestamps and the LiDAR pose. It requires no CVAT account, model weights or network connection. Sequence 003 was evaluated without downloading its annotations.

| Sequence 003 measurement | Observed |
| --- | ---: |
| Native camera frames and matching indexed sweeps | 80/80 |
| Sweeps containing returns from both sensors | 80/80 |
| Sensor 0 returns | 8,748,902 |
| Sensor 1 returns | 5,308,654 |
| Median absolute timestamp difference | 49.841 ms |
| Maximum absolute timestamp difference | 49.882 ms |
| H.264 clip decoded | 80 frames at 10 fps, 8.0 s |

Frames are paired by native index. The printed offset is camera time minus sweep time. The camera timestamp precedes the sweep timestamp throughout this sequence. The top view follows the LiDAR position in world axes, with X rightward and Y upward. The rings mark 25 and 50 metres. Return counters cover the full sweep, including points beyond the display. These measurements establish input availability and timing. Identity recovery and exit have null scores because the tool generates no object predictions.

## Local use

Use Python 3.12, the [local CPU requirements](../../deploy/local-cpu-requirements.txt), an FFmpeg binary with libx264 on PATH, and an authorized native PandaSet copy. From the repository root, supply the scene directory and a new output directory.

```text
python -m eval.pandaset_sensor_review /path/to/pandaset/003 ./review-003
python -m unittest discover -s tests -p test_pandaset_sensor_review.py
```

The output directory contains the MP4 and JSON receipt. Each row records source digests, timestamps and counts. The receipt includes dataset terms and a digest of the rendered clip. On the evaluated machine that digest was `efbdbcfdf59562aebdad10022732b9f068ba2125ea1a5a62484a59bac2f10d48`. Encoded video bytes may vary across FFmpeg builds.

The reader accepts the native numeric sweep layout verified for sequence 003. It inspects pickle opcodes as data and extracts the two numeric buffers after schema validation. Other layouts fail explicitly. The output is assembled in a temporary directory and published only after every pair and the encoder complete.

[PandaSet by Hesai and Scale AI](https://pandaset.org/) is distributed under CC BY 4.0 and the additional PandaSet Dataset Terms.
