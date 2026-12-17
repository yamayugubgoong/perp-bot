# perp-bot

บอท Telegram แจ้งเตือน Binance USDT-M perpetual แยกขาดจาก megatrend-harness: repo, container, token บอท และข้อมูล (SQLite) เป็นของตัวเองทั้งหมด เฟส 2 (ส่งออเดอร์ผ่าน Telegram) จะทำในนี้ คีย์ที่สั่งเทรดได้จะได้ไม่ไปอยู่ใกล้ harness เลย

## เงื่อนไข

สแกนทุก `SCAN_SECONDS` (60) วินาที ด้วย API สาธารณะของ Binance ไม่ต้องใช้คีย์

1. Top `TOP_N` (10) gainer 24 ชม. เฉพาะสัญญา USDT-M **perpetual** ที่ยังเทรดอยู่ (ไม่นับ spot และสัญญารายไตรมาส)
2. Funding ล่าสุด ≤ `FUNDING_MAX` (−0.005 = −0.5%) และสัญญามีรอบ funding อยู่ใน `FUNDING_INTERVALS` (1 ชม., 4 ชม.)
3. RSI(14) กราฟ 5 นาที ≥ `RSI_MIN` (90) คิดแบบ Wilder เหมือน TradingView รวมแท่งที่กำลังวิ่ง

## การแจ้งเตือน

- **เริ่มผ่านครบ 3 ข้อ:** ชื่อเหรียญ ราคา %24h อันดับ funding กับรอบ funding และเวลาจ่ายรอบถัดไป และ RSI มีปุ่ม "เปิดใน Binance" กับปุ่ม 🔕 เงียบ 1 / 4 / 24 ชม. (กดซ้ำเพื่อเปิดแจ้งเตือนคืน)
- **หลุดเงื่อนไข:** ถ้าไม่ผ่านติดกัน `EXIT_CONFIRM_SCANS` (2) รอบ บอทจะตอบกลับข้อความแจ้งเตือนเดิม บอกว่าหลุดข้อไหน (funding / RSI / ตกจาก top 10) ราคาขยับไปเท่าไหร่จากตอนแจ้ง และผ่านอยู่นานแค่ไหน
- ถ้ากลับมาผ่านใหม่ภายใน `REALERT_COOLDOWN_MIN` (30) นาทีหลังแจ้งครั้งก่อน จะไม่แจ้งซ้ำ แต่ถ้าพ้นช่วงนั้นหรือหมดเวลาเงียบแล้วยังผ่านอยู่ ค่อยแจ้งตอนนั้น
- เหรียญที่เงียบไว้จะไม่มีทั้งข้อความแจ้งเตือนและข้อความหลุดเงื่อนไข

คำสั่ง: `/status` (top 10 ล่าสุด พร้อม ✓/✗ ทีละเงื่อนไข), `/muted`, `/unmute BTCUSDT`, `/help`

บอทคุยกับ `TELEGRAM_CHAT_ID` ห้องเดียวเท่านั้น คนอื่นที่ส่ง `/start` จะได้แค่เลข chat id ของตัวเอง ส่วนปุ่มกับคำสั่งอื่นๆ บอทไม่สนใจ

## ติดตั้ง (Lightsail เครื่องเดียวกับ harness)

1. ใน Telegram ไปที่ @BotFather → `/newbot` → ก๊อป token (บอท**ตัวใหม่** ไม่ใช่ตัวของ harness)
2. บน server:
   ```bash
   cd ~ && git clone git@github.com:<you>/perp-bot.git && cd perp-bot
   cp .env.example .env && nano .env        # ใส่ TELEGRAM_BOT_TOKEN=...
   docker compose up -d --build
   ```
3. เปิดบอทตัวใหม่ใน Telegram แล้วส่ง `/start` → บอทตอบเลข chat id กลับมา
4. ใส่เลขนั้นใน `.env` เป็น `TELEGRAM_CHAT_ID=...` แล้วรัน `docker compose up -d` อีกรอบ
5. ส่ง `/status` เพื่อดูว่าสแกนอยู่จริง

ดู log: `docker compose logs -f bot` · ลองสแกนรอบเดียวในเทอร์มินัลโดยไม่ส่ง Telegram: `docker compose run --rm bot python -m perp_bot scan`

น่าจะใช้ RAM ไม่เกิน ~60 MB ข้อมูล (สถานะการแจ้งเตือน, เหรียญที่เงียบ) อยู่ใน Docker volume ชื่อ `botdata`

## Tests

```bash
pip install requests pytest && python -m pytest -q tests
```
