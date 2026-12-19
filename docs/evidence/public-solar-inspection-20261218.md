# Public thermal solar inspection baseline

The existing image tagger was retrained in a Python virtual environment on two Infrared Solar Modules classes. Training used 712 images, validation used 100, and the held-out split contained 188. The selected checkpoint was epoch 21, SHA-256 `3f71ba3a69e861319fa591d2794b9f3bd52898945ef6676e7f8777c45883ac01`.

| Gold class | Predicted Cell | Predicted No-Anomaly |
|---|---:|---:|
| Cell | 71 | 20 |
| No-Anomaly | 24 | 73 |

The clean-image accuracy was 144/188. Under blur and JPEG compression the accuracy was 148/188, but Cell recall fell from 71/91 to 65/91. The predictions are image-level proposals. This experiment provides no pixel-mask, persistent-identity or long-video performance estimate.

The CVAT XML tag exports were compared against the saved original-image predictions by filename. A disposable CVAT Cloud task was created with the 188 original held-out images, two provisional source labels and one job spanning frames 0–187. No model annotations were submitted. Enterprise attributes, permissions and workflow remain to be qualified separately.
