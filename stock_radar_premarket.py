# stock_radar_premarket.py
import os
import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
import requests

# ==========================================
# ⚙️ 設定區
# ==========================================
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")

TARGET_STOCKS = [
    {"id": "2330", "name": "台積電"},
    {"id": "0050", "name": "元大台灣50"}
]

TZ_TW = ZoneInfo("Asia/Taipei")


# ==========================================
# 1. 抓取足量歷史資料並計算 MA5, MA10, MA20, MA120
# ==========================================
def get_twse_stock_data(stock_id):
    """
    維持原汁原味 TWSE 官方 API 抓取 7 個月資料，
    加入重試機制與完整錯誤 Log，避免在 GitHub Actions 被擋。
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.twse.com.tw/zh/trading/historical/stock-day.html"
    }
    
    all_rows = []
    fields = []
    now = datetime.now(TZ_TW)
    
    for m in range(7):
        target_date = now - timedelta(days=m * 30)
        date_str = target_date.strftime("%Y%m01")
        url = f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?response=json&date={date_str}&stockNo={stock_id}"
        
        for attempt in range(2):
            try:
                res = requests.get(url, headers=headers, timeout=12)
                data = res.json()
                stat = data.get("stat")
                
                if stat == "OK" and "data" in data:
                    if not fields:
                        fields = data.get("fields", [])
                    all_rows.extend(data["data"])
                    time.sleep(0.8)
                    break
                elif "查詢頻率過高" in str(stat):
                    print(f"⚠️ [{stock_id}] {date_str} 觸發頻率限制，休息 3.5 秒後重試...")
                    time.sleep(3.5)
                else:
                    print(f"⚠️ [{stock_id}] {date_str} TWSE 回應非 OK: {stat}")
                    break
            except Exception as e:
                print(f"⚠️ 抓取 {stock_id} 月份 {date_str} 異常: {e}")
                time.sleep(2)

    if not all_rows:
        print(f"❌ [{stock_id}] 未能累積任何歷史資料！")
        return None

    try:
        df = pd.DataFrame(all_rows, columns=fields)
        df = df.drop_duplicates(subset=["日期"]).sort_values("日期").reset_index(drop=True)
        
        df["收盤價"] = df["收盤價"].astype(str).str.replace(",", "").astype(float)
        df["成交股數"] = df["成交股數"].astype(str).str.replace(",", "").astype(int)

        close_prices = df["收盤價"]
        current_price = close_prices.iloc[-1]
        today_volume = df["成交股數"].iloc[-1] // 1000

        ma5 = round(close_prices.tail(5).mean(), 2)
        ma10 = round(close_prices.tail(10).mean(), 2) if len(close_prices) >= 10 else round(close_prices.mean(), 2)
        ma20 = round(close_prices.tail(20).mean(), 2) if len(close_prices) >= 20 else round(close_prices.mean(), 2)
        ma120 = round(close_prices.tail(120).mean(), 2) if len(close_prices) >= 120 else round(close_prices.mean(), 2)

        return {
            "date": df["日期"].iloc[-1],
            "price": current_price,
            "volume_lots": today_volume,
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "ma120": ma120,
            "profit_5d": current_price >= ma5,
            "profit_10d": current_price >= ma10,
            "profit_20d": current_price >= ma20,
            "profit_120d": current_price >= ma120
        }
    except Exception as e:
        print(f"⚠️ 解析 {stock_id} 均線數據失敗: {e}")
        return None


# ==========================================
# 2. 抓取隔夜重大訊息（走官方 OpenAPI JSON 正門）
# ==========================================
def parse_mops_datetime(date_str, time_str):
    """防呆解析：支援 115/11/03 與 15:55:14 或 155514"""
    try:
        d_clean = re.sub(r"[^\d/]", "", str(date_str))
        parts = d_clean.split('/')
        year = int(parts[0]) + 1911
        month = int(parts[1])
        day = int(parts[2])

        t_clean = str(time_str).strip().replace(" ", "")
        if ":" in t_clean:
            t_parts = t_clean.split(":")
            h, m, s = int(t_parts[0]), int(t_parts[1]), int(t_parts[2])
        elif len(t_clean) >= 6:
            h = int(t_clean[:2])
            m = int(t_clean[2:4])
            s = int(t_clean[4:6])
        else:
            return None

        dt = datetime(year, month, day, h, m, s, tzinfo=TZ_TW)
        return dt
    except Exception as e:
        print(f"⚠️ 時間解析失敗 [{date_str}] [{time_str}]: {e}")
        return None

def get_overnight_mops(stock_id):
    """
    使用 TWSE 官方開放資料 OpenAPI (上市公司即時重大訊息)
    免爬 HTML、免猜 POST 參數、100% 回傳標準 JSON
    """
    url = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }

    now = datetime.now(TZ_TW)
    days_
