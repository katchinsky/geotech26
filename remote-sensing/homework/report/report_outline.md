# Land-cover map of the Aveiro coast, February 2025 — report outline (1 page)

Target: ~450 words + 3 figures + 1 table. Each section below gives the text to write (bullets) and the figure it uses.

---

## 1. Data and download (2–3 sentences)
- AOI from `aoi.kml`. Work in EPSG:32629, on a 10 m grid of 3884 × 4389 px.
- Searched the Copernicus Data Space catalogue with OData for S2MSI2A, February 2025, cloud cover ≤ 30 %. Downloaded the .SAFE products with a token.
- 3 products found:
  - 5 Feb T29TNE + T29TNF: clear, but split across two tiles.
  - 22 Feb T29TNE: cloudy, and covers only the south part.
- Used **5 Feb** and mosaicked the two tiles. 22 Feb only fills pixels that are still empty.

## 2. Pre-processing (3–4 sentences) → **Fig. 1**
- Read every band with a boundless window over the snapped AOI bounds. This clips the data and keeps the georeference correct at the tile edge.
- 10 m bands: B02, B03, B04, B08. 20 m bands: B11, B12, resampled to the 10 m grid (bilinear `reproject`).
- Features:
  - NDVI and MNDWI.
  - Slope and illumination from Copernicus DEM GLO-30, with sun angles from the tile metadata. Elevation was left out because it let the model memorise location.
  - July 2025 NDVI (24 Jul Sentinel-2, clouds masked by SCL), to separate crops from soil by season.
- Feature stack: 11 layers.
- For the U-Net only: per-band z-score.

![Fig. 1](figs/fig1_composite.png)
*Fig. 1 – 5 Feb 2025 mosaic, true colour and false colour (SWIR).*

## 3. Training samples (3–4 sentences) → **Fig. 2**
- 160 polygons digitised in QGIS on the composite plus a basemap: Built-up 34, Cropland 25, Forest 31, Soil 38, Wetlands 16, Water 16.
- Cleaned them over several rounds:
  - Polygons the models kept misclassifying out-of-fold were checked by eye and dropped or relabelled.
  - Samples were added for weak cases: industrial roofs, forest on shaded slopes, fields.
- Lesson worth one sentence: label what the ground looks like **in February**. Relabelling by summer NDVI made the map worse.
- Split by **polygon** (85 / 15 % per class), so that neighbouring pixels can't leak from train into test.

![Fig. 2](figs/fig2_samples.png)
*Fig. 2 – Training polygons by class.*

## 4. Classification (4–5 sentences)
| Model | Key settings |
|---|---|
| Random Forest | 70 trees, `max_features=2`, `class_weight="balanced_subsample"` |
| CatBoost | depth 6, lr 0.005, ≤ 2000 iterations, early stopping on held-out polygons, balanced class weights, macro-F1 |
| **U-Net (final)** | ResNet-18 encoder pretrained on ImageNet (first conv widened to 11 bands); 128 px chips, stride 64; rot90/flip augmentation; weighted cross-entropy that ignores unlabelled pixels; AdamW + one-cycle, lr 1e-3, batch 8, 25 epochs, best-validation checkpoint |

- One sentence on why the U-Net won: it uses the surrounding pixels, so the map is less speckled. Fig. 3 shows the difference in the ocean and in towns.

## 5. Results and export (3–4 sentences) → **Fig. 3 + Table 1**
- Export: GeoTIFF, UInt8, deflate (lossless), 10 m, 3884 × 4389, EPSG:32629, nodata 0, class codes 1–6 with a colour table embedded. *(Checked on `Map_DL_UNet_sp_ind.tif`.)*
- Validated against the 162 ground-truth points on the course site: **OA 77.2 %** (U-Net) vs ~75 % (RF / CatBoost).

![Fig. 3](figs/fig3_maps.png)
*Fig. 3 – Random Forest vs U-Net map.*

**Table 1 – U-Net accuracy per class (162 GT points)**

| Class | Producer's | User's | F1 |
|---|---:|---:|---:|
| Built-up | 56 % | 82 % | 0.67 |
| Cropland | 72 % | 72 % | 0.72 |
| Forest | 94 % | 79 % | 0.86 |
| Bare soil | 48 % | 52 % | 0.50 |
| Wetlands | 100 % | 87 % | 0.93 |
| Water | 88 % | 100 % | 0.94 |

## 6. Limitations (2 sentences)
- Built-up and bare soil look alike spectrally: large industrial roofs, quarries, sand.
- Soil is confused with forest in clear-cuts that have grown back green by February.
- What would help next: texture features and more samples in the U-Net's low-confidence areas.

---

### Optional extra figures (only if there's space)
- `figs/nb_tiles.png` – how the Sentinel-2 tiles cover the AOI (shows why the mosaic is needed).
- The U-Net confidence map (notebook cell 80). Its output isn't saved in the notebook, so re-run the cell and save the figure.
