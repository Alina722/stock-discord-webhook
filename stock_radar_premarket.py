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
# 2. 抓取隔夜重大訊息（防呆解析版）
# ==========================================
def parse_mops_datetime(date_str, time_str):
    """防呆解析：支援 15:55:14 或 155514 等多種格式"""
    try:
        # 清理並提取民國年月日
        d_clean = re.sub(r"[^\d/]", "", str(date_str))
        parts = d_clean.split('/')
        year = int(parts[0]) + 1911
        month = int(parts[1])
        day = int(parts[2])

        # 清理時間字串
        t_clean = str(time_str).strip().replace(" ", "")
        
        # 情況 A: 帶冒號 "15:55:14"
        if ":" in t_clean:
            t_parts = t_clean.split(":")
            h, m, s = int(t_parts[0]), int(t_parts[1]), int(t_parts[2])
        # 情況 B: 純數字 "155514"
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
    抓取官方重大訊息：自動嘗試 t05st01 (歷史) 與 t05st02 (當日)
    """
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Content-Type": "application/x-www-form-urlencoded"
    }

    now = datetime.now(TZ_TW)
    days_back = 3 if now.weekday() == 0 else 1
    start_window = (now - timedelta(days=days_back)).replace(hour=13, minute=30, second=0, microsecond=0)
    
    # 盤前自動跑鎖定 08:30，手動測試則寬限到當前時間
    premarket_cutoff = now.replace(hour=8, minute=30, second=0, microsecond=0)
    end_window = premarket_cutoff if now <= premarket_cutoff else now

    roc_year = str(now.year - 1911)

    # 雙向保險：歷史 t05st01 與 今日 t05st02 都抓
    endpoints = [
        ("https://mops.twse.com.tw/mops/web/ajax_t05st01", {"encodeURIComponent": "1", "step": "1", "firstin": "1", "off": "1", "year": roc_year, "co_id": stock_id}),
        ("https://mops.twse.com.tw/mops/web/ajax_t05st02", {"encodeURIComponent": "1", "step": "1", "firstin": "1", "off": "1", "order": "2", "type": "today", "co_id": stock_id})
    ]

    announcements = []
    seen_subjects = set()

    for url, payload in endpoints:
        try:
            res = requests.post(url, data=payload, headers=headers, timeout=12)
            if "<table" not in res.text:
                continue

            tables = pd.read_html(res.text, flavor="lxml")
            for t in tables:
                # 扁平化欄位
                if isinstance(t.columns, pd.MultiIndex):
                    t.columns = [str(c[-1]).strip() for c in t.columns]
                else:
                    t.columns = [str(c).strip() for c in t.columns]

                if "主旨" not in t.columns:
                    continue

                for _, row in t.iterrows():
                    subject = str(row.get("主旨", "")).strip()
                    time_str = str(row.get("發言時間", "")).strip()
                    date_str = str(row.get("發言日期", "")).strip()

                    if not subject or subject == "nan" or "主旨" in subject:
                        continue

                    dt = parse_mops_datetime(date_str, time_str)
                    
                    if dt and (start_window <= dt <= end_window):
                        key = f"{date_str}_{time_str}_{subject}"
                        if key not in seen_subjects:
                            seen_subjects.add(key)
                            print(f"🎯 成功捕捉重訊: [{date_str} {time_str}] {subject}")
                            announcements.append(f"⏱️ `{date_str} {time_str}`\n📢 **{subject}**")

        except Exception as e:
            print(f"⚠️ 抓取 {stock_id} 重訊異常 ({url}): {e}")

    return announcements


# ==========================================
# 3. 組裝 Discord Embed 卡片
# ==========================================
def build_premarket_card(stock_info, stock_data, announcements, countdown_str):
    stock_id = stock_info["id"]
    stock_name = stock_info["name"]

    if announcements:
        card_color = 0xF39C12
        mops_content = "\n\n".join(announcements[:3])
    else:
        card_color = 0x2ECC71 if stock_data["profit_5d"] else 0xE74C3C
        mops_content = "🟢 **隔夜無重大營運申報**\n（內部無利空事件，關注外圍美股與台指期夜盤）"

    def status_tag(is_profit, label):
        return f"🟢 **站穩{label}**" if is_profit else f"🔴 **跌破{label}**"

    st_5d = status_tag(stock_data["profit_5d"], "週線")
    st_10d = status_tag(stock_data["profit_10d"], "雙週線")
    st_20d = status_tag(stock_data["profit_20d"], "月線")
    st_120d = status_tag(stock_data["profit_120d"], "半年線")

    embed = {
        "title": f"🌅 盤前雷達：{stock_name} ({stock_id})",
        "description": f"前日收盤基準：`民國 {stock_data['date']}`\n{countdown_str}",
        "color": card_color,
        "fields": [
            {
                "name": "📌 前日定格行情",
                "value": f"**收盤價：** `{stock_data['price']}` 元\n**成交量：** `{stock_data['volume_lots']:,}` 張",
                "inline": True
            },
            {
                "name": "🛡️ 成本獲利防線矩陣",
                "value": (
                    f"• **MA5（週線）：** `{stock_data['ma5']}` 元 ({st_5d})\n"
                    f"• **MA10（雙週線）：** `{stock_data['ma10']}` 元 ({st_10d})\n"
                    f"• **MA20（月線）：** `{stock_data['ma20']}` 元 ({st_20d})\n"
                    f"• **MA120（半年線）：** `{stock_data['ma120']}` 元 ({st_120d})"
                ),
                "inline": False
            },
            {
                "name": "🏛️ 隔夜 MOPS 重大訊息過濾",
                "value": mops_content,
                "inline": False
            }
        ],
        "footer": {
            "text": "GitHub Actions 自動排程推送"
        },
        "timestamp": datetime.now(TZ_TW).isoformat()
    }
    return embed


# ==========================================
# 4. 主執行入口
# ==========================================
if __name__ == "__main__":
    now_tw = datetime.now(TZ_TW)
    print(f"🚀 [{now_tw.strftime('%Y-%m-%d %H:%M:%S')}] 啟動盤前情報雷達 (2330 + 0050)...")
    
    if not DISCORD_WEBHOOK_URL:
        raise ValueError("❌ 找不到 DISCORD_WEBHOOK_URL 環境變數，請先在 GitHub Secrets 設定！")

    market_open = now_tw.replace(hour=9, minute=0, second=0, microsecond=0)
    time_diff = market_open - now_tw
    total_seconds = int(time_diff.total_seconds())

    if total_seconds > 0:
        minutes, seconds = divmod(total_seconds, 60)
        countdown_str = f"⏳ 距離 09:00 開盤尚餘：**{minutes} 分 {seconds} 秒**"
    else:
        countdown_str = "🟢 **台股現已正式開盤交易中**"

    cards = []

    for item in TARGET_STOCKS:
        sid = item["id"]
        sname = item["name"]
        print(f"📡 正在處理 [{sname} ({sid})] 歷史走勢與隔夜情報...")

        stock_data = get_twse_stock_data(sid)
        time.sleep(2)

        mops_info = get_overnight_mops(sid)
        time.sleep(2)

        if stock_data:
            card = build_premarket_card(item, stock_data, mops_info, countdown_str)
            cards.append(card)

    if cards:
        print(f"📦 打包完成，共 {len(cards)} 張多週期防線卡片，推播至 Discord...")
        payload = {
            "username": "台股盤前情報雷達",
            "embeds": cards
        }
        res = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
        if res.status_code == 204:
            print("🎉 多週期盤前大禮包已順利送達頻道！")
        else:
            print(f"❌ 推送失敗: {res.status_code}, {res.text}")
