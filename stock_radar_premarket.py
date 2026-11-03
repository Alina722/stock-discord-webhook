# stock_radar_premarket.py
import requests
import pandas as pd
import time
from datetime import datetime, timedelta
import os

# ==========================================
# ⚙️ 設定區
# ==========================================
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")

TARGET_STOCKS = [
    {"id": "2330", "name": "台積電"},
    {"id": "0050", "name": "元大台灣50"}
]


# ==========================================
# 1. 抓取證交所最新收盤數據與均線
# ==========================================
def get_twse_stock_data(stock_id):
    """取得最近一個交易日的收盤價、成交量與 MA5/MA20 成本防線"""
    url = f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?response=json&stockNo={stock_id}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }

    try:
        response = requests.get(url, headers=headers, timeout=10)
        data = response.json()

        if data.get("stat") != "OK":
            return None

        df = pd.DataFrame(data["data"], columns=data["fields"])
        df["收盤價"] = df["收盤價"].str.replace(",", "").astype(float)
        df["成交股數"] = df["成交股數"].str.replace(",", "").astype(int)

        close_prices = df["收盤價"]
        current_price = close_prices.iloc[-1]
        today_volume = df["成交股數"].iloc[-1] // 1000

        ma5 = round(close_prices.tail(5).mean(), 2)
        ma20 = round(close_prices.tail(20).mean(), 2) if len(close_prices) >= 20 else round(close_prices.mean(), 2)

        return {
            "date": df["日期"].iloc[-1],
            "price": current_price,
            "volume_lots": today_volume,
            "ma5": ma5,
            "ma20": ma20,
            "profit_5d": current_price >= ma5,
            "profit_20d": current_price >= ma20
        }
    except Exception as e:
        print(f"⚠️ 抓取 {stock_id} 行情失敗: {e}")
        return None


# ==========================================
# 2. 抓取 13:30 ～ 今日 08:30 的隔夜重磅訊息
# ==========================================
def parse_mops_datetime(date_str, time_str):
    """解析民國字串轉為標準西元 datetime"""
    try:
        parts = date_str.split('/')
        year = int(parts[0]) + 1911
        month = int(parts[1])
        day = int(parts[2])
        time_clean = time_str.split()[0]
        return datetime.strptime(f"{year}-{month:02d}-{day:02d} {time_clean}", "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None

def get_overnight_mops(stock_id):
    """
    抓取官方重大訊息，精準鎖定前一交易日 13:30 至今日 08:30 之間發布的公告
    週一執行時會自動往前包辦整段週末
    """
    url = "https://mops.twse.com.tw/mops/web/ajax_t05st02"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Content-Type": "application/x-www-form-urlencoded"
    }
    payload = {
        "encodeURIComponent": "1",
        "step": "1",
        "firstin": "1",
        "off": "1",
        "order": "2",
        "type": "today",
        "co_id": stock_id
    }

    now = datetime.now()
    days_back = 3 if now.weekday() == 0 else 1
    # 監控起點：前一交易日 13:30:00
    start_window = (now - timedelta(days=days_back)).replace(hour=13, minute=30, second=0, microsecond=0)
    # 監控終點：今日 08:30:00（若晚上手動測試，則以當前時間為終點）
    end_window = now.replace(hour=8, minute=30, second=0, microsecond=0)
    if now > end_window:
        end_window = now

    announcements = []

    try:
        res = requests.post(url, data=payload, headers=headers, timeout=10)
        if "<table" not in res.text:
            return []

        tables = pd.read_html(res.text, flavor="lxml")
        if len(tables) < 2:
            return []

        df_mops = tables[1]
        for _, row in df_mops.iterrows():
            subject = str(row.get("主旨", "")).strip()
            time_str = str(row.get("發言時間", "")).strip()
            date_str = str(row.get("發言日期", "")).strip()

            if not subject or subject == "nan":
                continue

            dt = parse_mops_datetime(date_str, time_str)
            if dt and (start_window <= dt <= end_window):
                announcements.append(f"⏱️ `{date_str} {time_str}`\n📢 **{subject}**")

        return announcements
    except ValueError:
        return []
    except Exception as e:
        print(f"⚠️ 解析 {stock_id} 盤前重訊失敗: {e}")
        return []


# ==========================================
# 3. 組裝盤前大禮包專用卡片
# ==========================================
def build_premarket_card(stock_info, stock_data, announcements):
    """將隔夜重訊與最新防線組裝成一張 Discord Embed 卡片"""
    stock_id = stock_info["id"]
    stock_name = stock_info["name"]

    if announcements:
        card_color = 0xF39C12  # 有隔夜突發公告：警戒橘黃
        mops_content = "\n\n".join(announcements[:3])
    else:
        card_color = 0x2ECC71 if stock_data["profit_5d"] else 0xE74C3C
        mops_content = "🟢 **隔夜無重大營運申報**\n（內部無利空事件，開盤主要關注外圍盤勢與美股連動）"

    status_5d = "🟢 **買方仍處獲利區**" if stock_data["profit_5d"] else "🔴 **近 5 日進場者轉為浮虧套牢**"
    status_20d = "🟢 **站穩月線防守區**" if stock_data["profit_20d"] else "🔴 **跌破月線成本線**"

    embed = {
        "title": f"🌅 盤前情報雷達：{stock_name} ({stock_id})",
        "description": f"前日收盤基準：`民國 {stock_data['date']}`｜監控區間：前日 13:30 ～ 今晨 08:30",
        "color": card_color,
        "fields": [
            {
                "name": "📌 前日定格行情",
                "value": f"**收盤價：** `{stock_data['price']}` 元\n**成交量：** `{stock_data['volume_lots']:,}` 張",
                "inline": True
            },
            {
                "name": "🛡️ 成本獲利防線",
                "value": f"**MA5：** `{stock_data['ma5']}` 元 ({status_5d})\n**MA20：** `{stock_data['ma20']}` 元 ({status_20d})",
                "inline": False
            },
            {
                "name": "🏛️ 隔夜 MOPS 重大訊息過濾",
                "value": mops_content,
                "inline": False
            }
        ]
    }
    return embed


# ==========================================
# 4. 主執行入口
# ==========================================
if __name__ == "__main__":
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"🚀 [{now_str}] 啟動盤前雙標的大禮包雷達 (2330 + 0050)...")
    
    if not DISCORD_WEBHOOK_URL:
        raise ValueError("❌ 找不到 DISCORD_WEBHOOK_URL 環境變數，請先在 GitHub Secrets 設定！")

    cards = []

    for item in TARGET_STOCKS:
        sid = item["id"]
        sname = item["name"]
        print(f"📡 正在處理 [{sname} ({sid})] 隔夜情報...")

        # 抓行情防線
        stock_data = get_twse_stock_data(sid)
        time.sleep(1)

        # 抓 13:30 ~ 08:30 隔夜重訊
        mops_info = get_overnight_mops(sid)
        time.sleep(1)

        if stock_data:
            card = build_premarket_card(item, stock_data, mops_info)
            cards.append(card)

    if cards:
        print(f"📦 打包完成，共 {len(cards)} 張盤前卡片，推播至 Discord...")
        payload = {
            "username": "台股盤前情報雷達",
            "embeds": cards
        }
        res = requests.post(DISCORD_WEBHOOK_URL, json=payload)
        if res.status_code == 204:
            print("🎉 盤前雙標的大禮包已順利送達頻道！")
        else:
            print(f"❌ 推送失敗: {res.status_code}, {res.text}")
