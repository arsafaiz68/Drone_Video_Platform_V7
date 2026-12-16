"""Model pengenalan titik pemantauan hasil training operator (lokal, numpy + OpenCV).

* ``frame_descriptor`` — vektor fitur visual satu frame (warna, tata letak warna, orientasi tepi).
  Dipakai SAMA PERSIS saat training dan saat analisis video, sehingga model hasil training langsung
  dapat dipakai analisis.
* ``train_classifier`` — regresi logistik multinomial (softmax) ber-regularisasi L2 dengan bobot
  kelas seimbang, dilatih full-batch. Prediksi tingkat video = rata-rata log-probabilitas frame.
* ``cross_validate`` — validasi silang per VIDEO (frame dari video yang sama tidak pernah berada di
  data latih dan data uji sekaligus) untuk mengukur akurasi yang jujur.
* ``PointClassifier`` — memuat file config AI (JSON) hasil ekspor dan memprediksi probabilitas titik.
* ``ordered_segmentation`` — menyusun zona titik berurutan (sesuai lintasan) dari probabilitas frame
  dengan dynamic programming, sehingga urutan alur pemantauan tetap terjaga.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

FEATURE_NAME = "dvp-frame-v1"
CONFIG_FORMAT = "dvp-point-classifier"
CONFIG_FORMAT_VERSION = 1


# ====================================================================== fitur
def frame_descriptor(frame_bgr) -> np.ndarray:
    """Deskriptor 211 dimensi: histogram HSV 16x8 (akar), tata letak warna Lab 4x4,
    histogram orientasi tepi 2x2x8, dan statistik global (kepadatan tepi, kecerahan, kontras)."""
    import cv2
    h, w = frame_bgr.shape[:2]
    if w != 160:
        frame_bgr = cv2.resize(frame_bgr, (160, max(2, int(h * 160 / w))), interpolation=cv2.INTER_AREA)
    hsv = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256]).flatten()
    hist = np.sqrt(hist / (hist.sum() + 1e-9))
    lab = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2LAB)
    layout = cv2.resize(lab, (4, 4), interpolation=cv2.INTER_AREA).astype(np.float32).flatten() / 255.0
    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    ang = (np.arctan2(gy, gx) % np.pi) / np.pi  # orientasi tanpa arah, 0..1
    bins = np.minimum((ang * 8).astype(int), 7)
    gh, gw = gray.shape
    orient = []
    for r in range(2):
        for c in range(2):
            sl = (slice(r * gh // 2, (r + 1) * gh // 2), slice(c * gw // 2, (c + 1) * gw // 2))
            oh = np.bincount(bins[sl].ravel(), weights=mag[sl].ravel(), minlength=8)
            orient.append(oh / (oh.sum() + 1e-9))
    orient = np.concatenate(orient)
    edge = float((mag > 60).mean())
    stats = np.array([edge, gray.mean() / 255.0, gray.std() / 128.0], np.float32)
    return np.concatenate([hist, layout, orient, stats]).astype(np.float32)


FEATURE_DIM = 128 + 48 + 32 + 3


# ====================================================================== training
def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def train_classifier(X: np.ndarray, y: np.ndarray, n_classes: int, l2: float = 1e-3,
                     iters: int = 400, lr: float = 0.5) -> dict:
    """Latih regresi logistik softmax. ``y`` berisi indeks kelas 0..n_classes-1."""
    X = np.asarray(X, np.float64)
    mean = X.mean(axis=0)
    std = X.std(axis=0) + 1e-6
    Z = (X - mean) / std
    n, d = Z.shape
    Y = np.zeros((n, n_classes))
    Y[np.arange(n), y] = 1.0
    counts = np.bincount(y, minlength=n_classes).astype(float)
    cw = np.where(counts > 0, n / (n_classes * np.maximum(counts, 1)), 0.0)
    sw = cw[y][:, None] / n
    W = np.zeros((d, n_classes))
    b = np.zeros(n_classes)
    mW, vW, mb, vb = np.zeros_like(W), np.zeros_like(W), np.zeros_like(b), np.zeros_like(b)
    b1, b2 = 0.9, 0.999
    for it in range(1, iters + 1):  # Adam full-batch
        P = _softmax(Z @ W + b)
        G = (P - Y) * sw
        gW = Z.T @ G + l2 * W
        gb = G.sum(axis=0)
        mW = b1 * mW + (1 - b1) * gW
        vW = b2 * vW + (1 - b2) * gW ** 2
        mb = b1 * mb + (1 - b1) * gb
        vb = b2 * vb + (1 - b2) * gb ** 2
        step = lr * 0.1 * np.sqrt(1 - b2 ** it) / (1 - b1 ** it)
        W -= step * mW / (np.sqrt(vW) + 1e-8)
        b -= step * mb / (np.sqrt(vb) + 1e-8)
    return {"mean": mean, "std": std, "W": W, "b": b}


def predict_proba(params: dict, X: np.ndarray) -> np.ndarray:
    Z = (np.asarray(X, np.float64) - params["mean"]) / params["std"]
    return _softmax(Z @ params["W"] + params["b"])


def video_predict(params: dict, X: np.ndarray) -> np.ndarray:
    """Probabilitas tingkat video: softmax dari rata-rata log-probabilitas frame."""
    lp = np.log(predict_proba(params, X) + 1e-9).mean(axis=0, keepdims=True)
    return _softmax(lp)[0]


def cross_validate(samples: list[tuple], n_classes: int, folds: int = 5, seed: int = 7) -> dict:
    """Validasi silang per VIDEO. ``samples`` = [(fitur_frame, kelas)] atau [(fitur_frame, kelas, grup)].
    Semua bagian titik dari video (grup) yang sama selalu berada di fold yang sama, sehingga model
    diuji pada video yang belum pernah dilihatnya. Prediksi dinilai per bagian titik."""
    groups = [smp[2] if len(smp) > 2 else i for i, smp in enumerate(samples)]
    uniq = list(dict.fromkeys(groups))
    rng = np.random.default_rng(seed)
    rng.shuffle(uniq)
    folds = max(2, min(folds, len(uniq)))
    fold_of_group = {g: k % folds for k, g in enumerate(uniq)}
    fold_of = [fold_of_group[g] for g in groups]
    conf = np.zeros((n_classes, n_classes), int)
    frame_ok = frame_n = 0
    for f in range(folds):
        tr = [i for i in range(len(samples)) if fold_of[i] != f]
        te = [i for i in range(len(samples)) if fold_of[i] == f]
        if not te or not tr:
            continue
        X = np.concatenate([samples[i][0] for i in tr])
        y = np.concatenate([np.full(len(samples[i][0]), samples[i][1]) for i in tr])
        params = train_classifier(X, y, n_classes)
        for i in te:
            Xi, ci = samples[i][0], samples[i][1]
            conf[ci, int(video_predict(params, Xi).argmax())] += 1
            fp = predict_proba(params, Xi).argmax(axis=1)
            frame_ok += int((fp == ci).sum())
            frame_n += len(fp)
    total = conf.sum()
    per_class = [float(conf[k, k] / conf[k].sum()) if conf[k].sum() else None for k in range(n_classes)]
    return {"video_accuracy": float(np.trace(conf) / total) if total else None,
            "frame_accuracy": float(frame_ok / frame_n) if frame_n else None,
            "per_class_recall": per_class, "confusion": conf.tolist(), "folds": folds,
            "videos": len(uniq)}


# ====================================================================== config AI
def build_config(params: dict, template: dict, classes: list[str], metrics: dict, extra: dict) -> dict:
    names = {p["code"]: p["name"] for p in template["points"]}
    return {
        "format": CONFIG_FORMAT,
        "format_version": CONFIG_FORMAT_VERSION,
        "kind": "point_classifier",
        "template_code": template["code"],
        "template_name": template["name"],
        "classes": classes,
        "points": [{"code": c, "name": names.get(c, c)} for c in classes],
        "feature": {"name": FEATURE_NAME, "dim": int(len(params["mean"]))},
        "model": {"type": "softmax_regression",
                  "mean": [round(float(x), 6) for x in params["mean"]],
                  "std": [round(float(x), 6) for x in params["std"]],
                  "W": [[round(float(x), 6) for x in row] for row in params["W"]],
                  "b": [round(float(x), 6) for x in params["b"]]},
        "metrics": metrics,
        **extra,
    }


def validate_config(cfg: dict) -> None:
    if not isinstance(cfg, dict) or cfg.get("format") != CONFIG_FORMAT:
        raise ValueError("Bukan file config AI pengenalan titik (format tidak dikenal).")
    if cfg.get("feature", {}).get("name") != FEATURE_NAME:
        raise ValueError("Versi fitur config tidak cocok dengan aplikasi ini.")
    m = cfg.get("model") or {}
    k, d = len(cfg.get("classes") or []), len(m.get("mean") or [])
    if k < 2 or d != FEATURE_DIM or len(m.get("W") or []) != d or len((m.get("W") or [[]])[0]) != k:
        raise ValueError("Isi config AI rusak atau tidak lengkap.")


class PointClassifier:
    """Model pengenalan titik yang dimuat dari file config AI."""

    def __init__(self, cfg: dict, path: str | None = None):
        validate_config(cfg)
        self.cfg = cfg
        self.path = path
        self.template_code = cfg["template_code"]
        self.classes: list[str] = [str(c) for c in cfg["classes"]]
        m = cfg["model"]
        self.params = {"mean": np.array(m["mean"]), "std": np.array(m["std"]),
                       "W": np.array(m["W"]), "b": np.array(m["b"])}
        acc = (cfg.get("metrics") or {}).get("video_accuracy")
        self.accuracy = float(acc) if acc is not None else None
        self.name = f"{cfg.get('template_name', self.template_code)} v{cfg.get('version', '?')}"

    @classmethod
    def load(cls, path: str | Path) -> "PointClassifier":
        with open(path, encoding="utf-8") as fh:
            return cls(json.load(fh), str(path))

    def proba(self, descriptors) -> np.ndarray:
        return predict_proba(self.params, np.asarray(descriptors))


# ====================================================================== segmentasi berurutan
def ordered_segmentation(logp: np.ndarray) -> list[int]:
    """Bagi T frame menjadi K segmen berurutan (label 0..K-1, masing-masing >= 1 frame) yang
    memaksimalkan jumlah log-probabilitas. Mengembalikan indeks awal tiap segmen (panjang K)."""
    T, K = logp.shape
    if T < K:
        raise ValueError("Frame lebih sedikit dari jumlah titik.")
    NEG = -1e18
    dp = np.full((T, K), NEG)
    back = np.zeros((T, K), np.int8)  # 0 = tetap di label sama, 1 = pindah dari label sebelumnya
    dp[0, 0] = logp[0, 0]
    for t in range(1, T):
        stay = dp[t - 1]
        move = np.concatenate([[NEG], dp[t - 1, :-1]])
        better = move > stay
        dp[t] = np.where(better, move, stay) + logp[t]
        back[t] = better
    starts = [0] * K
    k = K - 1
    for t in range(T - 1, 0, -1):
        if back[t, k]:
            starts[k] = t
            k -= 1
            if k == 0:
                break
    return starts
