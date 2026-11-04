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
# 1. 抓取歷史走勢與計算均線
# ==========================================
def get_twse_stock_data(stock_id):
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
# 2. 抓取隔夜重大訊息（精簡標題 + 超連結跳轉）
# ==========================================
def parse_mops_datetime(date_str, time_str):
    try:
        d_clean = re.sub(r"\D", "", str(date_str))
        if len(d_clean) >= 6:
            year = int(d_clean[:-4]) + 1911
            month = int(d_clean[-4:-2])
            day = int(d_clean[-2:])
        elif "/" in str(date_str):
            parts = str(date_str).strip().split('/')
            year = int(parts[0]) + 1911
            month = int(parts[1])
            day = int(parts[2])
        else:
            return None

        t_clean = re.sub(r"\D", "", str(time_str))
        if len(t_clean) >= 6:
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
    url = "https://openapi.twse.com.tw/v1/opendata/t187ap04_L"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }

    now = datetime.now(TZ_TW)
    days_back = 3 if now.weekday() == 0 else 1
    start_window = (now - timedelta(days=days_back)).replace(hour=13, minute=30, second=0, microsecond=0)
    
    premarket_cutoff = now.replace(hour=8, minute=30, second=0, microsecond=0)
    end_window = premarket_cutoff if now <= premarket_cutoff else now

    announcements = []

    try:
        res = requests.get(url, headers=headers, timeout=12)
        if res.status_code == 200:
            data = res.json()
            for item in data:
                raw_values = [str(v).strip() for v in item.values()]
                if str(stock_id) in raw_values:
                    # 1. 抓取日期與時間
                    date_str = ""
                    time_str = ""
                    for k, v in item.items():
                        v_str = str(v).strip()
                        if ("日" in k or "Date" in k or "date" in k) and len(re.sub(r"\D", "", v_str)) >= 6:
                            date_str = v_str
                        if ("時" in k or "Time" in k or "time" in k) and len(re.sub(r"\D", "", v_str)) >= 6:
                            time_str = v_str

                    if not date_str or not time_str:
                        for v in raw_values:
                            clean_v = re.sub(r"\D", "", v)
                            if len(clean_v) == 7 and clean_v.startswith("11"):
                                date_str = v
                            elif len(clean_v) == 6 and not date_str:
                                date_str = v
                            elif len(clean_v) == 6 and date_str and v != date_str:
                                time_str = v

                    dt = parse_mops_datetime(date_str, time_str)
                    if dt and (start_window <= dt <= end_window):
                        # 2. 精確提取標題（優先找明確標題欄位，排除多行全文）
                        title = ""
                        for k, v in item.items():
                            k_lower = k.lower()
                            if ("主旨" in k or "subject" in k or "事由" in k or "brief" in k) and "詳細" not in k and "content" not in k_lower:
                                title = str(v).strip()
                                break
                        
                        # 如果找不到，挑選長度在 10 ~ 120 字元之間的單行精簡標題
                        if not title:
                            candidates = [
                                str(v).strip() for v in item.values()
                                if 10 <= len(str(v).strip()) <= 120 and "\n" not in str(v).strip()
                            ]
                            title = candidates[0] if candidates else "點擊查看重大申報條款"

                        # 限制最多 100 字，避免撐爆 Embed
                        if len(title) > 100:
                            title = title[:97] + "..."

                        t_clean = re.sub(r"\D", "", time_str)
                        d_clean = re.sub(r"\D", "", date_str)
                        display_date = f"{d_clean[:-4]}/{d_clean[-4:-2]}/{d_clean[-2:]}" if len(d_clean) >= 6 else date_str
                        display_time = f"{t_clean[:2]}:{t_clean[2:4]}:{t_clean[4:6]}" if len(t_clean) >= 6 else time_str

                        mops_url = "https://mops.twse.com.tw/mops/web/t05st02"
                        print(f"🎯 成功捕捉重訊: [{display_date} {display_time}] {title}")
                        announcements.append(
                            f"⏱️ `{display_date} {display_time}`\n"
                            f"📢 **[{title}]({mops_url})**"
                        )
        else:
            print(f"⚠️ TWSE OpenAPI 回應狀態碼: {res.status_code}")

    except Exception as e:
        print(f"⚠️ TWSE OpenAPI 抓取異常: {e}")

    return announcements


# ==========================================
# 3. 組裝 Discord Embed 卡片
# ==========================================
def build_premarket_card(stock_info, stock_data, announcements, countdown_str):
    stock_id = stock_info["id"]
    stock_name = stock_info["name"]

    if announcements:
        card_color = 0xF39C12
        mops_content = "\n\n".join(announcements[:2])  # 最多取 2 則，確保不爆字數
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
        "url": f"https://www.twse.com.tw/zh/trading/historical/stock-day.html",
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
            # 單獨推送每檔個股，避免彼此互相干擾或超出字數限制
            payload = {
                "username": "台股盤前情報雷達",
                "embeds": [card]
            }
            res = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
            if res.status_code == 204:
                print(f"✅ [{sname}] 卡片推送成功！")
            else:
                print(f"❌ [{sname}] 推送失敗: {res.status_code}, {res.text}")
            time.sleep(1)
