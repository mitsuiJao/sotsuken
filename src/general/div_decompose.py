"""乖離 Q1 の弱さがセンチメント由来か、株価の反動かを切り分ける。

使い方: python div_decompose.py [TICKER ...]   (省略時は divergence_multi の TICKERS)

1. D / -z_price / z_sent のそれぞれで 5 分位化し、将来リターンを比較
2. fwd_h ~ z_sent + z_price の回帰 (D = z_sent - z_price なので D は同時に入れられない)
3. fwd_h ~ Q1ダミー (+ z_price): 価格を入れると Q1 の弱さが消えるか

標準誤差: fwd が重なるため HAC。プールは銘柄固定効果 + 日付でまとめた HAC (Driscoll-Kraay 型)。
出力: data/divergence/decompose_regression.csv, data/chart/div_decompose.png
"""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import statsmodels.api as sm

from divergence_multi import (BLUE, CHART_DIR, GRID, HORIZONS, INK, MUTED, ORANGE, OUT_DIR,
                              QLABELS, TICKERS, divergence, load)

SORTS = {"D": "D", "−z_price": "neg_price", "z_sent": "z_sent"}
MODELS = {
    "z_sent+z_price": ["z_sent", "z_price"],
    "Dのみ": ["D"],
    "z_sentのみ": ["z_sent"],
    "z_priceのみ": ["z_price"],
    "Q1": ["q1"],
    "Q1+z_price": ["q1", "z_price"],
}
MAIN = "z_sent+z_price"


def build(ticker):
    close, sent, _ = load(ticker)
    df = divergence(close, sent).rename(columns={"divergence": "D"})
    logc = np.log(close)
    for h in HORIZONS:
        df[f"fwd{h}"] = (logc.shift(-h) - logc) * 100
    df = df.dropna()
    df["neg_price"] = -df["z_price"]
    for c in SORTS.values():
        df[f"q_{c}"] = pd.qcut(df[c], 5, labels=QLABELS)
    df["q1"] = (df["q_D"] == QLABELS[0]).astype(float)
    df["ticker"] = ticker
    return df.rename_axis("date").reset_index()


def lags(h):
    return max(5, 2 * h)


def fit(df, xs, h, maxlags=None, overlap=True):
    """OLS。プール (複数銘柄) なら銘柄固定効果 + 日付でまとめた HAC、単独なら Newey-West。
    overlap=False は重なりのない標本用 (プール: 日付クラスタ、単独: HC1)"""
    df = df.sort_values(["date", "ticker"])
    X = df[xs].astype(float)
    pooled = df["ticker"].nunique() > 1
    if pooled:
        X = pd.concat([X, pd.get_dummies(df["ticker"], dtype=float)], axis=1)
    else:
        X = sm.add_constant(X)
    time = pd.factorize(df["date"], sort=True)[0]
    m = sm.OLS(df[f"fwd{h}"], X)
    L = lags(h) if maxlags is None else maxlags
    if not overlap:
        return (m.fit(cov_type="cluster", cov_kwds={"groups": time}) if pooled
                else m.fit(cov_type="HC1"))
    if pooled:
        return m.fit(cov_type="hac-groupsum", cov_kwds={"time": time, "maxlags": L})
    return m.fit(cov_type="HAC", cov_kwds={"maxlags": L, "use_correction": True})


def nonoverlap(df, xs, h):
    """h 日おきの標本を開始位置 h 通りで推定し、係数と t の中央値を返す"""
    code = pd.factorize(df["date"], sort=True)[0]
    rs = [fit(df[code % h == o], xs, h, overlap=False) for o in range(h)]
    return (pd.concat([r.params[xs] for r in rs], axis=1).median(axis=1),
            pd.concat([r.tvalues[xs] for r in rs], axis=1).median(axis=1))


def regress(df, name):
    rows = []
    for model, xs in MODELS.items():
        for h in HORIZONS:
            r, r2 = fit(df, xs, h), fit(df, xs, h, maxlags=2 * lags(h))
            nb, nt = nonoverlap(df, xs, h)
            ci = r.conf_int()
            wald = (float(np.squeeze(r.t_test("z_sent + z_price = 0").pvalue))
                    if model == MAIN else np.nan)
            for x in xs:
                rows.append({"標本": name, "モデル": model, "h": h, "変数": x, "n": int(r.nobs),
                             "係数": r.params[x], "se": r.bse[x], "t": r.tvalues[x], "p": r.pvalues[x],
                             "ci_lo": ci.loc[x, 0], "ci_hi": ci.loc[x, 1], "t_ラグ2倍": r2.tvalues[x],
                             "係数_非重複": nb[x], "t_非重複": nt[x], "p_bs=-bp": wald})
    return rows


def holm(p):
    """Holm 補正後の p 値"""
    o = np.argsort(p)
    adj = np.maximum.accumulate((len(p) - np.arange(len(p))) * np.asarray(p)[o])
    out = np.empty(len(p))
    out[o] = np.minimum(adj, 1)
    return out


def quintiles(df):
    """変数 × 分位 → 平均将来リターン(%)"""
    cols = [f"fwd{h}" for h in HORIZONS]
    return {n: df.groupby(f"q_{c}", observed=True)[cols].mean().set_axis(HORIZONS, axis=1)
            for n, c in SORTS.items()}


def show_quintiles(df, name):
    base = df[[f"fwd{h}" for h in HORIZONS]].mean().set_axis(HORIZONS)
    qs = quintiles(df)
    print(f"\n[{name}] 5 分位別 平均将来リターン(%)  n={len(df)}")
    print(pd.concat(qs, axis=1).round(2).to_string())
    print("Q1 − 全体平均: " + "  ".join(
        f"{n}: " + " / ".join(f"{q.loc[QLABELS[0], h] - base[h]:+.2f}" for h in HORIZONS)
        for n, q in qs.items()))
    return qs


def chart(qs, res):
    fig, axes = plt.subplots(2, len(HORIZONS), figsize=(18, 11))
    for ax, h in zip(axes[0], HORIZONS):
        for i, (n, color) in enumerate(zip(SORTS, [INK, ORANGE, BLUE])):
            ax.bar(np.arange(5) + (i - 1) * 0.27, qs[n][h], width=0.25, color=color, label=f"{n} で分位化")
        ax.set_xticks(range(5), ["Q1", "Q2", "Q3", "Q4", "Q5"])
        ax.set_title(f"{h}日後 平均リターン (%、プール)", loc="left")
    axes[0][0].legend(frameon=False, fontsize=12)

    names = list(dict.fromkeys(res["標本"]))
    for ax, h in zip(axes[1], HORIZONS):
        for x, color, off, lab in (("z_sent", BLUE, -0.14, "b_s (z_sent)"),
                                   ("z_price", ORANGE, 0.14, "b_p (z_price)")):
            r = res[(res["モデル"] == MAIN) & (res["h"] == h) & (res["変数"] == x)].set_index("標本").loc[names]
            y = np.arange(len(names)) + off
            ax.errorbar(r["係数"], y, xerr=[r["係数"] - r["ci_lo"], r["ci_hi"] - r["係数"]],
                        fmt="o" if x == "z_sent" else "s", color=color, markersize=8, linewidth=2, label=lab)
        ax.axvline(0, color=MUTED, linewidth=0.8)
        ax.set_yticks(range(len(names)), names)
        ax.invert_yaxis()
        ax.set_title(f"{h}日先リターンへの係数と 95% 信頼区間 (%/1σ)", loc="left", fontsize=13)
    axes[1][0].legend(frameon=False, fontsize=12, ncol=2, loc="upper left", bbox_to_anchor=(0, -0.06))
    for ax in axes.flat:
        ax.spines[["top", "right"]].set_visible(False)
    for ax in axes[0]:
        ax.axhline(0, color=MUTED, linewidth=0.8)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    for ax in axes[1]:
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    fig.tight_layout()
    fig.savefig(CHART_DIR / "div_decompose.png", dpi=100)
    plt.close(fig)


if __name__ == "__main__":
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data = {t: build(t) for t in TICKERS}
    samples = dict(data)
    if len(data) > 1:
        samples["プール"] = pd.concat(data.values(), ignore_index=True)
        if "V" in data and len(data) > 2:
            samples["プール(V除く)"] = pd.concat([d for t, d in data.items() if t != "V"], ignore_index=True)

    qs, rows = {}, []
    for name, df in samples.items():
        qs[name] = show_quintiles(df, name)
        rows += regress(df, name)
    res = pd.DataFrame(rows)

    # 主判定: プールの z_sent 係数 (3 ホライズン) を Holm 補正
    main = (res["標本"] == "プール") & (res["モデル"] == MAIN) & (res["変数"] == "z_sent")
    res.loc[main, "p_Holm"] = holm(res.loc[main, "p"].to_numpy()) if main.any() else np.nan
    res.to_csv(OUT_DIR / "decompose_regression.csv", index=False)

    show = ["標本", "h", "変数", "n", "係数", "t", "p", "ci_lo", "ci_hi", "t_ラグ2倍", "t_非重複", "p_bs=-bp"]
    for model in MODELS:
        print(f"\n=== fwd_h(%) ~ {model} ===")
        print(res.loc[res["モデル"] == model, show].round(3).to_string(index=False))
    print("\n=== 主判定: プールの z_sent 係数 (Holm 補正) ===")
    print(res.loc[main, ["h", "係数", "t", "p"] + (["p_Holm"] if main.any() else [])].round(3).to_string(index=False))
    chart(qs["プール" if "プール" in qs else TICKERS[0]], res)
