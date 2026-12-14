"""Bounded numeric projections for inspect_data. No decisions or row values."""
from __future__ import annotations

import hashlib
import math

import numpy as np
import pandas as pd


def distribution(frame: pd.DataFrame, target: str, factor: str | None, split: str | None = None):
    if split is not None and (factor is None or split in {target, factor}):
        raise ValueError("Stratification needs three distinct columns")
    if target == factor:
        raise ValueError("Select distinct columns")
    columns = [target, factor] if factor else [target]
    if split is not None:
        columns.append(split)
    values = frame[columns].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    valid = values[np.isfinite(values).all(axis=1)]
    out = dict(target=target, factor=factor, valid=len(valid), excluded=len(frame)-len(valid))
    if not len(valid):
        return out
    # Order-independent digest keeps multiplicities, unlike a set of row hashes.
    hashes = pd.util.hash_pandas_object(frame, index=False).to_numpy(dtype="<u8")
    out["row_multiset"] = hashlib.sha256(np.sort(hashes).tobytes()).hexdigest()
    y = valid[:, 0]
    p05, q1, median, q3, p95 = np.quantile(y, [.05, .25, .5, .75, .95])
    iqr = q3 - q1
    keep = y[(y >= q1 - 1.5*iqr) & (y <= q3 + 1.5*iqr)]
    out.update(mean=y.mean(), median=median, p05=p05, p95=p95, q1=q1, q3=q3,
               sd_sample=y.std(ddof=1) if len(y)>1 else None, positive=int((y>0).sum()),
               zero=int((y==0).sum()), iqr_removed=len(y)-len(keep),
               iqr_mean=keep.mean() if len(keep) else None,
               winsor_mean=np.clip(y, p05, p95).mean())
    if factor:
        x = valid[:, 1]
        cut = np.median(x)
        lo = y[x <= cut]
        hi = y[x > cut]
        out.update(factor_median=cut, low_n=len(lo), low_mean=lo.mean(),
                   high_n=len(hi), high_mean=hi.mean() if len(hi) else None,
                   pearson=np.corrcoef(x, y)[0, 1] if np.ptp(x) and np.ptp(y) else None)
    if split is not None:
        z = valid[:, 2]
        pivot = np.median(z)
        strata = []
        for mask in (z <= pivot, z > pivot):
            low = y[mask & (x <= cut)]
            high = y[mask & (x > cut)]
            def average(a):
                return float(a.mean()) if len(a) and math.isfinite(a.mean()) else None
            strata.append(dict(low_n=len(low), high_n=len(high), low_mean=average(low), high_mean=average(high)))
        out.update(stratify=split, split_median=pivot, strata=strata)
    return {k: (float(v) if math.isfinite(v) else None) if isinstance(v, np.floating) else v
            for k, v in out.items()}
