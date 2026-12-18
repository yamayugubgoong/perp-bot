# perp-bot

บอท Telegram แจ้งเตือน Binance USDT-M perpetual แยกขาดจาก megatrend-harness: repo, container, token บอท และข้อมูล (SQLite) เป็นของตัวเองทั้งหมด เฟส 2 (ส่งออเดอร์ผ่าน Telegram) จะทำในนี้ คีย์ที่สั่งเทรดได้จะได้ไม่ไปอยู่ใกล้ harness เลย

## ชุดเงื่อนไข

ตั้งได้หลายชุดพร้อมกัน (สูงสุด 12 ชุด) แต่ละชุดเปิด/ปิดแยกกันได้ บอทสแกนทุก `SCAN_SECONDS` (60) วินาที ด้วย API สาธารณะของ Binance ไม่ต้องใช้คีย์ ทุกชุดใช้ข้อมูลตลาดชุดเดียวกันในแต่ละรอบ

แต่ละชุดมี:
- **เลือกเหรียญจาก:** Top gainer / Top loser / Volume 24 ชม. สูงสุด, กี่อันดับ (1–50), volume 24 ชม. ขั้นต่ำ (เฉพาะสัญญา USDT-M **perpetual** ที่ยังเทรด ไม่นับ spot และสัญญารายไตรมาส)
- **Funding rate** ≤ หรือ ≥ ค่าที่ตั้ง (%) จะจำกัดเฉพาะสัญญารอบ 1/2/4/8 ชม. ก็ได้
- **RSI(14)** timeframe 1m–4h, ≤ หรือ ≥ (Wilder เหมือน TradingView รวมแท่งที่กำลังวิ่ง)
- **Open interest เปลี่ยน** ใน 15m / 30m / 1h / 4h, ≤ หรือ ≥ ค่าที่ตั้ง (%)

เหรียญต้องผ่าน**ทุกข้อที่เปิดไว้**ในชุดนั้น ชุดแรกสร้างจากค่าใน `.env` ตอนเปิดบอทครั้งแรก หลังจากนั้นแก้ได้ 2 ทาง:

1. **Telegram:** `/rules` (ดู + ปุ่มเปิด/ปิด), `/rule 1`, `/new ชื่อ`, `/on 1`, `/off 1`, `/del 1`, และ `/set` เช่น
   ```
   /set 1 sort losers          /set 1 top 20          /set 1 minvol 5m
   /set 1 funding <=-0.5       /set 1 fundint 1,4     (หรือ any)
   /set 1 rsi 15m<=20          /set 1 oi 1h>=5        (ใส่ off เพื่อปิดข้อนั้น)
   ```
2. **เว็บ harness** หน้า "ชุดเงื่อนไขบอท" (ดูวิธีเชื่อมด้านล่าง)

แก้ชุดไหน ชุดนั้นจะเริ่มนับใหม่ เหรียญที่ผ่านเวอร์ชันใหม่จะได้แจ้งเตือนใหม่ และบอทสแกนรอบใหม่ทันทีหลังแก้

## การแจ้งเตือน

- **เข้าเงื่อนไข:** ชื่อชุด, ราคา, %24h, อันดับ, volume, funding + รอบ + เวลาจ่ายรอบถัดไป, RSI / OI (ถ้าชุดนั้นใช้) มีปุ่ม "เปิดใน Binance" กับ 🔕 เงียบ 1 / 4 / 24 ชม. (กดซ้ำเพื่อเปิดคืน)
- **หลุดเงื่อนไข:** ไม่ผ่านติดกัน `EXIT_CONFIRM_SCANS` (2) รอบ → ตอบกลับข้อความเดิม บอกข้อที่หลุด ราคาขยับจากตอนแจ้ง และผ่านอยู่นานแค่ไหน
- กลับมาผ่านใหม่ภายใน `REALERT_COOLDOWN_MIN` (30) นาที จะไม่แจ้งซ้ำ (ถ้าพ้นช่วงแล้วยังผ่านอยู่ค่อยแจ้ง)
- การเงียบเป็นรายเหรียญ ใช้กับทุกชุด เหรียญที่เงียบอยู่ไม่มีทั้งข้อความเข้าและหลุด
- ปิดชุดหรือลบชุด = ลืมสถานะของชุดนั้นเงียบๆ ไม่ส่งข้อความหลุด

คำสั่งอื่น: `/status` (ผลล่าสุด ส่งแยกข้อความละชุด แต่ละเหรียญมี market cap, %24h, ค่าแต่ละเงื่อนไขพร้อม ✅/✗ และราคาล่าสุด), `/muted`, `/unmute BTCUSDT`, `/help`

บอทคุยเฉพาะแชทที่อยู่ใน `TELEGRAM_CHAT_ID` ใส่ได้หลายแชทคั่นด้วยลูกน้ำ (แชทส่วนตัวหรือกลุ่มก็ได้) ทุกแชทได้แจ้งเตือนเหมือนกัน ข้อความหลุดเงื่อนไขตอบใต้ข้อความเดิมของแต่ละแชท ใช้คำสั่งกับปุ่มได้ทุกคน แต่ปุ่มเงียบจะเงียบให้ทุกแชท คนนอกรายชื่อที่ส่ง `/start` จะได้แค่เลข chat id ของตัวเอง (เอาไว้ให้เจ้าของเพิ่มเข้ารายชื่อ) ปุ่มกับคำสั่งอื่นๆ บอทไม่สนใจ

Market cap มาจาก CoinGecko (Binance futures ไม่มีข้อมูลนี้) จับคู่จากชื่อเหรียญ ถ้ามีหลายเหรียญชื่อซ้ำจะเลือกตัวที่ใหญ่สุด เลยเป็นตัวเลขคร่าวๆ ไว้ดูขนาดเท่านั้น ถ้า CoinGecko ล่มหรือหาไม่เจอจะขึ้น `MC –` ปิดได้ด้วย `SHOW_MARKET_CAP=0`

## ติดตั้ง (Lightsail เครื่องเดียวกับ harness)

1. ใน Telegram ไปที่ @BotFather → `/newbot` → ก๊อป token (บอท**ตัวใหม่** ไม่ใช่ตัวของ harness)
2. บน server:
   ```bash
   cd ~ && git clone git@github.com:<you>/perp-bot.git && cd perp-bot
   cp .env.example .env && nano .env        # ใส่ TELEGRAM_BOT_TOKEN=...
   docker compose up -d --build
   ```
3. เปิดบอทตัวใหม่ใน Telegram แล้วส่ง `/start` → บอทตอบเลข chat id กลับมา
4. ใส่เลขนั้นใน `.env` เป็น `TELEGRAM_CHAT_ID=...` (หลายคน: ให้แต่ละคนกด `/start` เอาเลขมา แล้วใส่ `TELEGRAM_CHAT_ID=เลข1,เลข2`) แล้วรัน `docker compose up -d` อีกรอบ
5. ส่ง `/status` เพื่อดูว่าสแกนอยู่จริง

### เชื่อมเว็บ harness (หน้า "ชุดเงื่อนไขบอท")

บอทเปิด API เล็กๆ ไว้ใน Docker network ชื่อ `perpnet` เท่านั้น ไม่เปิดพอร์ตออกนอกเครื่อง และต้องมี token ทุกครั้ง API นี้แก้ได้แค่ชุดเงื่อนไขกับอ่านผลสแกน (ในเฟส 2 ห้ามเพิ่มคำสั่งเทรดเข้า API นี้)

1. สร้าง token: `openssl rand -hex 24`
2. `~/perp-bot/.env` → `API_TOKEN=<token>` แล้ว `docker compose up -d` (บอทต้องขึ้นก่อน เพราะเป็นตัวสร้าง network `perpnet`)
3. `~/megatrend-harness/.env` → เพิ่ม
   ```
   PERP_BOT_URL=http://perp-bot:8080
   PERP_BOT_TOKEN=<token เดียวกัน>
   ```
4. `~/megatrend-harness/docker-compose.override.yml` (ไฟล์บน server) → เพิ่มให้ web เข้า network:
   ```yaml
   services:
     web:
       networks: [default, perpnet]
   networks:
     perpnet:
       external: true
   ```
   (ถ้าไฟล์มี `services:` / `web:` อยู่แล้ว ให้เพิ่มแค่บรรทัด `networks:` ใต้ `web:` และบล็อก `networks:` ล่างสุด)
5. `cd ~/megatrend-harness && docker compose up -d web`

ดู log: `docker compose logs -f bot` · ลองสแกนรอบเดียวในเทอร์มินัลโดยไม่ส่ง Telegram: `docker compose run --rm bot python -m perp_bot scan`

น่าจะใช้ RAM ไม่เกิน ~60 MB ข้อมูล (ชุดเงื่อนไข, สถานะการแจ้งเตือน, เหรียญที่เงียบ) อยู่ใน Docker volume ชื่อ `botdata`

## Tests

```bash
pip install requests pytest && python -m pytest -q tests
```
