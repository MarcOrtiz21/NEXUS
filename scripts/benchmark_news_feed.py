import statistics
import time
from types import SimpleNamespace
from unittest.mock import patch
import risk_filters.news_feed as news

feeds = [{"name": f"feed-{i}", "url": f"https://example.test/{i}"} for i in range(12)]
titles = ["Fed and CPI: Apple updates QQQ", "China chip demand affects MSFT",
          "Dollar index climbs as Intel earnings surprise", "Gold, S&P 500 and Tesla",
          "Taiwan's semiconductor suppliers", "Bond rates keep TLT flat",
          "New assets publish NFP report", "Euro-dollar resilient", "No news today",
          "SPY: inflation & recession", "Rate decision and GDP for Asia", "Brent steady"]
def rss(url, *, timeout):
    time.sleep(.025)
    i = int(url.split("/")[-1])
    return SimpleNamespace(entries=[{"title": f"{titles[(i + j) % 12]} — {i}-{j}",
              "summary": "Semiconductor concern in China, no monetary action."} for j in range(10)])

def run():
    with patch.object(news, "RSS_FEEDS", feeds), patch.object(news, "NEWSAPI_KEY", None), \
         patch.object(news, "_parse_rss_feed", side_effect=rss) as req:
        values = []
        for i in range(4):
            t = time.perf_counter()
            items = news.fetch_news_items(budget_seconds=8)
            values.append(time.perf_counter() - t)
            assert len(items) == 120
        print("first=%.4f median_next=%.4f rss_calls=%d items=%d" %
               (values[0], statistics.median(values[1:]), req.call_count, len(items)))
run()
