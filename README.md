# Mening botim

Sizning o'rningizga oddiy savollarga javob beradi, kanalni reja bo'yicha yuritadi, izohlarga javob beradi.

## 1. Kalitlar
1. @BotFather → /newbot → tokenni oling (BOT_TOKEN).
2. @BotFather → botingiz sozlamalari → Business Mode (Secretary Mode) ni yoqing.
3. O'z Telegram ID raqamingizni @userinfobot orqali bilib oling (OWNER_ID).
4. AI kalit (kamida bittasi):
   - GROQ_API_KEY: console.groq.com (bepul tarif bor)
   - GEMINI_API_KEY: aistudio.google.com (bepul tarif bor)
   - ANTHROPIC_API_KEY: platform.claude.com (pullik, Claude.ai obunasi o'rnini bosmaydi)
   Bir nechtasini kiritsangiz, `AI_PROVIDERS=groq,gemini,anthropic` tartibida urinadi:
   birinchisi xato bersa yoki limiti tugasa, keyingisiga o'tadi. Model nomlari o'zgarsa,
   GROQ_MODEL, GEMINI_MODEL, MODEL o'zgaruvchilari bilan almashtiring.
5. neon.tech da baza yarating, ulanish satrini oling (DATABASE_URL).

Kalitlarni hech kimga yubormang va GitHub'ga yuklamang.

## 2. Render
1. Kodni GitHub'ga (yopiq repo) yuklang.
2. Render → New → Blueprint → reponi tanlang → o'zgaruvchilarni kiriting.
3. Bepul tarif 15 daqiqa so'rov bo'lmasa uxlaydi. Rejadagi postlar vaqtida chiqishi uchun
   UptimeRobot kabi xizmatdan har 10 daqiqada `https://<servis>.onrender.com/` ga ping yuboring,
   yoki pullik tarifga o'ting. Bepul 750 soat barcha bepul servislaringiz uchun umumiy.

Kompyuterda sinash: `pip install -r requirements.txt`, o'zgaruvchilarni o'rnating, `python bot.py`.

## 3. Telegramga ulash
- **Shaxsiy chatlar:** Telegram → Sozlamalar → Telegram Business (yoki "Chat Automation") →
  Chatbots → bot username. "Xabarlarga javob berish" ruxsatini yoqing. Qaysi chatlarga kirishini
  o'zingiz tanlaysiz; yaqinlaringizni chiqarib qo'ying.
- **Kanal:** botni kanalga admin qiling (post yozish huquqi), CHANNEL_ID ga @username yozing.
- **Izohlar:** botni kanalga ulangan muhokama guruhiga admin qiling.

## 4. Birinchi sozlash (botga o'zingiz yozasiz)
    /rejim tekshiruv
    /bilim Kurs: ..., davomiyligi ..., jadval ..., manzil ...
    /uslub Assalomu alaykum! ... (o'zingiz yozgan 10–20 ta haqiqiy javob)
    /reja 7 senariy matni, har kuni 19:00 da

Avval `tekshiruv` rejimida 2–3 kun ishlating. Javoblar yoqsa `/rejim auto` qiling.

## 5. Kanalni mustaqil yuritish
    /senariy Python boshlovchilar kanali. Har kuni 09:00 da maslahat, 19:00 da topshiriq, yakshanba xulosa. Haftada bir marta kurs eslatmasi.
    /kanal_avto on
Bot har soatda tekshiradi: reja 2 kundan qisqa qolsa, senariy bo'yicha 7 kunlik yangisini o'zi tuzadi
va tasdiqsiz chiqaradi. Oldingi postlarni takrorlamaydi, kuniga 3 tadan ko'p chiqarmaydi (MAX_PER_DAY).
Yangi reja tuzilganda sizga xabar keladi. `/navbat` da postni bekor qilasiz, `/kanal_avto off` hammasini to'xtatadi.
Kanalga o'zingiz qo'lda yozgan postlar ham bot uslubiga qo'shiladi. Faktlar (narx, sana) uchun `/bilim` ni to'ldiring,
bot o'zi o'ylab topmaydi.

## 6. Sotuv rejimi (konsultatsiya va "Vujudga shifo")
    /sotuv
Ma'lumotlar (narx, aksiya, mahsulot) bazaga yuklanadi. Mijoz sotib olishga tayyor bo'lsa, bot ism va telefonini so'raydi
va sizga "🛒 Yangi buyurtma" xabarini yuboradi, to'lovni o'zingiz kelishasiz.
Og'ir ruhiy holat belgisi bo'lsa, bot sotmaydi, mijozga iliq xabar va 112 ni eslatadi, sizga "🚨 SHOSHILINCH" yuboradi.
Bot mahsulotni dori deb ko'rsatmaydi, davolash va natijani va'da qilmaydi (ai.py ichidagi SALES_GUARD).

## Bilib qo'ying
- Shaxsiy chatda o'zingiz yozsangiz, bot o'sha chatda 30 daqiqa jim turadi (qayta ishga tushsa, bu unutiladi).
- Ovozli xabar va rasmlar sizga yuboriladi.
- Server qayta ishga tushsa, javob kutayotgan oxirgi bir necha soniyadagi xabar yo'qolishi mumkin.
- Xabarlar matni javob tayyorlash uchun Claude API'ga yuboriladi va bazada saqlanadi.
