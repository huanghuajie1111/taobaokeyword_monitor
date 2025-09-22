import json
import time
import logging
import re
import os
from pathlib import Path
from urllib.parse import quote

import requests
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "monitor.log"
SEEN_PATH = BASE_DIR / "seen.json"
COOKIE_PATH = BASE_DIR / "taobao_cookies.json"

# ===== 你的浏览器和驱动路径 =====
CHROME_PATH = r"C:\chrome-test\chrome.exe"  # 建议把测试版 Chrome 移到这个目录
CHROMEDRIVER_PATH = r"C:\selenium\chromedriver.exe"

# ---------------- 配置与日志 ----------------
def load_config():
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    raise FileNotFoundError("缺少 config.json 配置文件")

def init_logging():
    logging.basicConfig(
        filename=str(LOG_PATH),
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        encoding="utf-8"
    )
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    logging.getLogger().addHandler(console)

def load_seen():
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text(encoding="utf-8"))
    return {}

def save_seen(seen):
    SEEN_PATH.write_text(json.dumps(seen, ensure_ascii=False, indent=2), encoding="utf-8")

# ---------------- 推送 ----------------
def send_serverchan(sendkey, title, content):
    if not sendkey:
        logging.info("未配置 sendkey，跳过推送")
        return
    url = f"https://sctapi.ftqq.com/{sendkey}.send"
    data = {"title": title, "desp": content}
    try:
        r = requests.post(url, data=data, timeout=15)
        logging.info(f"推送结果: {r.status_code} {r.text[:100]}")
    except Exception as e:
        logging.warning(f"推送失败: {e}")

# ---------------- 浏览器初始化（前台+免登录） ----------------
def init_driver():
    options = Options()
    if os.path.exists(CHROME_PATH):
        options.binary_location = CHROME_PATH
    # 不加 headless，不加 no-sandbox，确保前台可见
    options.add_argument("--disable-blink-features=AutomationControlled")
    service = Service(CHROMEDRIVER_PATH)
    driver = webdriver.Chrome(service=service, options=options)
    driver.set_page_load_timeout(30)
    return driver

def load_cookies(driver):
    """加载本地 Cookie"""
    if COOKIE_PATH.exists():
        cookies = json.loads(COOKIE_PATH.read_text(encoding="utf-8"))
        driver.get("https://www.taobao.com/")
        for cookie in cookies:
            if 'expiry' in cookie:
                cookie['expiry'] = int(cookie['expiry'])
            driver.add_cookie(cookie)
        driver.refresh()
        logging.info("已加载本地 Cookie，尝试免登录")
        time.sleep(3)

def save_cookies(driver):
    """保存当前 Cookie"""
    cookies = driver.get_cookies()
    COOKIE_PATH.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
    logging.info("已保存 Cookie")

def ensure_login(driver):
    """确保已登录淘宝"""
    driver.get("https://www.taobao.com/")
    time.sleep(2)
    try:
        login_btn = driver.find_element(By.LINK_TEXT, "亲，请登录")
        logging.info("检测到未登录，请扫码...")
        login_btn.click()
        time.sleep(25)  # 给你扫码时间
        save_cookies(driver)
    except:
        logging.info("检测到已登录状态")

# ---------------- 公共工具 ----------------
def extract_sales_num(sales_str):
    m = re.search(r"(\d+)", sales_str.replace(",", ""))
    return int(m.group(1)) if m else 0

def analyze_sales(items):
    total_sales = sum(extract_sales_num(it.get("sales", "")) for it in items)
    daily_sales = round(total_sales / 30, 2)
    return total_sales, daily_sales

def filter_new_items(keyword, platform, items, seen):
    seen.setdefault(keyword, {}).setdefault(platform, [])
    new_items = []
    for it in items:
        uid = it["link"]
        if uid not in seen[keyword][platform]:
            seen[keyword][platform].append(uid)
            new_items.append(it)
    return new_items

def sort_and_limit(items, limit=30):
    return sorted(items, key=lambda x: extract_sales_num(x.get("sales", "")), reverse=True)[:limit]

# ---------------- 抓取函数（取销量前30） ----------------
def search_taobao(driver, keyword):
    url = f"https://s.taobao.com/search?q={quote(keyword)}"
    driver.get(url)
    items = []
    page = 1
    while len(items) < 100 and page <= 5:
        WebDriverWait(driver, 10).until(
            EC.presence_of_all_elements_located((By.CSS_SELECTOR, ".item"))
        )
        for el in driver.find_elements(By.CSS_SELECTOR, ".item"):
            try:
                title = el.find_element(By.CSS_SELECTOR, ".title").text
                price = el.find_element(By.CSS_SELECTOR, ".price").text
                shop = el.find_element(By.CSS_SELECTOR, ".shopname").text
                link = el.find_element(By.CSS_SELECTOR, ".title a").get_attribute("href")
                sales = el.find_element(By.CSS_SELECTOR, ".deal-cnt").text
                items.append({"platform": "淘宝", "title": title, "price": price, "shop": shop, "link": link, "sales": sales})
            except:
                continue
        try:
            next_btn = driver.find_element(By.CSS_SELECTOR, ".next")
            if "disabled" in next_btn.get_attribute("class"):
                break
            next_btn.click()
            page += 1
            time.sleep(2)
        except:
            break
    return sort_and_limit(items, 30)

# ---------------- 主流程 ----------------
def monitor_once(cfg, seen):
    driver = init_driver()  # 前台可见
    try:
        load_cookies(driver)
        ensure_login(driver)
        for kw in cfg["keywords"]:
            logging.info(f"监控关键词: {kw}")
            all_new = []
            analysis_results = []
            for func in [search_taobao]:  # 这里可以加 search_tmall_hk, search_jd_global
                platform_name = func.__name__.replace("search_", "")
                items = func(driver, kw)
                total_sales, daily_sales = analyze_sales(items)
                logging.info(f"[{platform_name}] 前30总销量: {total_sales}, 日均销量: {daily_sales}")
                analysis_results.append(f"{platform_name} 前30总销量: {total_sales}, 日均销量: {daily_sales}")
                new_items = filter_new_items(kw, platform_name, items, seen)
                if new_items:
                    all_new.extend(new_items)
            if all_new:
                msg = "\n\n".join([f"{i['platform']} | {i['title']} | {i['price']} | {i['shop']} | {i['sales']} | {i['link']}" for i in all_new])
                msg += "\n\n" + "\n".join(analysis_results)
                send_serverchan(cfg["sendkey"], f"[{kw}] 新商品监控结果", msg)
        save_seen(seen)
    finally:
        driver.quit()

def main():
    cfg = load_config()
    init_logging()
    seen = load_seen()
    while True:
        monitor_once(cfg, seen)
        time.sleep(cfg["interval"])

if __name__ == "__main__":
    main()
