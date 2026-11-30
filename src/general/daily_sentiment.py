import pandas as pd
from pathlib import Path
import os
import sys
from dotenv import load_dotenv
import pandas_market_calendars as mcal

load_dotenv()

DATA_DIR = Path(os.getenv("FNSPID_PATH"))
TICKER = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
ARTICLES_SENTIMENT_PATH = DATA_DIR / f"{TICKER}_article_sentiment.parquet"
OUTPUT_PATH = DATA_DIR / f"{TICKER}_daily_sentiment.parquet"

df = pd.read_parquet(ARTICLES_SENTIMENT_PATH)


ts = pd.to_datetime(df["Date"], utc=True)

nasdaq = mcal.get_calendar("NASDAQ")
sched = nasdaq.schedule(
    start_date=ts.min().date() - pd.Timedelta(days=7),
    end_date=ts.max().date() + pd.Timedelta(days=7),
)

# FNSPID の Date はほぼ日付のみ (00:00 UTC)。n 日中のいつ出たか分からないので、
# n 日の記事は n より後の最初の営業日 (の引け) に割り当てる
news_date = ts.dt.tz_localize(None).dt.normalize()
idx = sched.index.searchsorted(news_date, side="right")
valid = idx < len(sched)
df = df[valid].copy()
df["trade_date"] = sched.index[idx[valid]]

df_daily = (
    df.groupby(["trade_date"])
    .agg(sent=("score", "mean"), neu=("neutral", "mean"), n_news=("score", "count"))
    .reset_index()
)

print(df_daily)

df_daily.to_parquet(OUTPUT_PATH, index=False)


