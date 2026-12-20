"""K-means + PCA on AlphaEarth embeddings of the photographed pixels (Portugal only)."""
import os
import sys
from pathlib import Path

import ee
import numpy as np
import pandas as pd
import rasterio

PROJECT = Path(__file__).resolve().parent
OUT = PROJECT / "outputs"              # cache of the sampled embeddings goes here
YEAR, SEED = 2025, 0

with rasterio.open(PROJECT / "outputs/photos.tif") as src:
    counts = src.read(1)
    rows, cols = np.nonzero(counts > 0)
    lon, lat = rasterio.transform.xy(src.transform, rows, cols)
px = pd.DataFrame({"lon": lon, "lat": lat, "count": counts[rows, cols].astype(int)})
print(len(px), "photographed pixels")

cache = OUT / "eda_pixels.pkl"
if cache.exists():
    px = pd.read_pickle(cache)
else:
    ee.Initialize(project=os.environ.get("GEE_PROJECT"))
    names = [f"A{i:02d}" for i in range(64)]
    emb = (ee.ImageCollection("GOOGLE/SATELLITE_EMBEDDING/V1/ANNUAL")
           .filterDate(f"{YEAR}-01-01", f"{YEAR + 1}-01-01").mosaic())
    lc = ee.ImageCollection("ESA/WorldCover/v200").first().rename("lc")
    image = emb.addBands(lc)
    grid = ee.Projection("EPSG:4326").atScale(30)
    found = {}
    for start in range(0, len(px), 1000):
        part = px.iloc[start:start + 1000]
        fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([p.lon, p.lat]), {"i": int(i)})
                                   for i, p in part.iterrows()])
        for f in image.sampleRegions(fc, ["i"], projection=grid).getInfo()["features"]:
            found[f["properties"]["i"]] = f["properties"]
        print(start, end="\r")
    props = pd.DataFrame.from_dict(found, orient="index")
    px = px.join(props[names + ["lc"]]).dropna(subset=names)
    px.to_pickle(cache)

from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import silhouette_score

X = px[[f"A{i:02d}" for i in range(64)]].to_numpy()
X = X / np.linalg.norm(X, axis=1, keepdims=True)
print(len(X), "with embeddings")

scores = {}
for k in range(2, 9):
    m = KMeans(k, n_init=10, random_state=SEED).fit(X)
    scores[k] = (m.inertia_, silhouette_score(X, m.labels_, sample_size=5000, random_state=SEED))
print(pd.DataFrame(scores, index=["inertia", "silhouette"]).T.round(3))

K = int(sys.argv[1]) if len(sys.argv) > 1 else 5   # number of clusters
km = KMeans(K, n_init=20, random_state=SEED).fit(X)
order = np.argsort(-np.bincount(km.labels_, minlength=K))
px["cluster"] = np.argsort(order)[km.labels_]

LC = {10: "tree", 20: "shrub", 30: "grass", 40: "crop", 50: "built-up", 60: "bare", 70: "snow",
      80: "water", 90: "wetland", 95: "mangrove", 100: "moss"}
px["landcover"] = px.lc.map(LC)
big = {"Lisboa": (-9.139, 38.713), "Porto": (-8.611, 41.150)}
def within(p, km_r=20):
    lon0, lat0 = p
    return np.hypot((px.lon - lon0) * 111.32 * np.cos(np.radians(lat0)), (px.lat - lat0) * 111.32) < km_r
px["big_city"] = within(big["Lisboa"]) | within(big["Porto"])
U = X
cos_in = [float(np.mean(U[px.cluster == c][:2000] @ U[px.cluster == c][:2000].T)) for c in range(K)]
summary = px.groupby("cluster").agg(pixels=("count", "size"), mean_count=("count", "mean"),
                                    share_2plus=("count", lambda c: (c >= 2).mean()),
                                    lisbon_porto=("big_city", "mean"),
                                    mean_lat=("lat", "mean"), mean_lon=("lon", "mean"))
summary["cos_within"] = cos_in
lc_tab = pd.crosstab(px.cluster, px.landcover, normalize="index").round(2)
pd.set_option("display.width", 200)
print(summary.round(3))
print(lc_tab)
print("all pixels land cover:\n", px.landcover.value_counts(normalize=True).round(3))

pca = PCA(2, random_state=SEED).fit(X)
xy = pca.transform(X)
ev = pca.explained_variance_ratio_
print("explained variance", ev.round(3))
rng = np.random.default_rng(SEED)
i, j = rng.integers(0, len(U), (2, 200_000))
print("mean cos random pairs", float(((U[i] * U[j]).sum(1))[i != j].mean()))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), gridspec_kw={"width_ratios": [1, 1, 0.62]})
for c in range(K):
    axes[0].scatter(*xy[px.cluster == c].T, s=3, alpha=0.5, color=COLORS[c], label=f"cluster {c}", rasterized=True)
axes[0].legend(frameon=False, markerscale=4, fontsize=9)
axes[0].set_title("k-means clusters")
sc = axes[1].scatter(*xy.T, s=3, c=np.log10(px["count"]), cmap="Blues", vmin=-0.3, rasterized=True)
fig.colorbar(sc, ax=axes[1], label="log10(photos per pixel)")
axes[1].set_title("photos per pixel")
for ax in axes[:2]:
    ax.set(xlabel=f"PC1 ({ev[0]:.0%})", ylabel=f"PC2 ({ev[1]:.0%})")
    ax.spines[["top", "right"]].set_visible(False)
for c in range(K):
    d = px[px.cluster == c]
    axes[2].scatter(d.lon, d.lat, s=1, color=COLORS[c], alpha=0.6, rasterized=True)
axes[2].set(title="clusters on the map", xticks=[], yticks=[], aspect=1 / np.cos(np.radians(39.5)))
for s in axes[2].spines.values():
    s.set_visible(False)
plt.tight_layout()
plt.savefig(OUT / "eda_kmeans_pca.png", dpi=200)

fig, axes = plt.subplots(1, 2, figsize=(8, 2.6))
ks = list(scores)
for ax, n, t in zip(axes, [0, 1], ["inertia", "silhouette"]):
    ax.plot(ks, [scores[k][n] for k in ks], marker="o", color="#2a78d6")
    ax.set(title=t, xlabel="k")
    ax.spines[["top", "right"]].set_visible(False)
plt.tight_layout()
plt.savefig(OUT / "eda_kselect.png", dpi=200)
