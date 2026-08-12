BARSAN R35.4.0 — Adaptive Query Intelligence / Railway

این نسخه برای پاسخ دقیق و کامل از آموزش‌ها و منابع آپلودشده طراحی شده است.

رفتار مورد انتظار:
- سؤال کلی/فهرستی: تمام بندهای همان موضوع را برگرداند. مثال: اگر شرایط استخدام 10 مورد است، هر 10 مورد.
- سؤال جزئی/تصمیمی: فقط نتیجه همان سناریو + دلیل/شرط لازم. قوانین مناطق یا موضوعات دیگر اضافه نشوند.
- پارافرایز: عبارت‌های متفاوت با همان معنا باید به موضوع درست هدایت شوند.
- منبع طولانی: قبل از پاسخ به logical sectionها تقسیم و فقط evidence لازم انتخاب می‌شود.

API:
API جدید لازم نیست. AI_QUERY_UNDERSTANDING و AI_EVIDENCE_SELECTOR از provider pool موجود استفاده می‌کنند. برای دقت بیشتر Query Planner با route استاندارد و خروجی محدود (حداکثر 240 توکن) اجرا می‌شود و خودش پاسخ کسب‌وکاری تولید نمی‌کند.

Railway:
- فایل کامل: RAILWAY_VARIABLES_R35_4_0.txt
- برای سرویس موجود: RAILWAY_VARIABLES_PATCH_R35_4_0.txt را اعمال کنید و API Key/JWT/Provider encryption secret معتبر فعلی را حفظ کنید.
- PORT را دستی نسازید؛ Railway مقدار runtime را تزریق می‌کند.
- healthcheckPath=/livez و timeout=20 ثانیه است.

پس از Deploy:
AUTO_REINDEX_LEGACY_SOURCES=true باعث می‌شود منابعی که با ingestion version قدیمی ایندکس شده‌اند دوباره chunk/index شوند. فایل اصلی منبع باید در Volume موجود باشد. پاسخ‌های کش قدیمی نیز به‌دلیل namespace جدید استفاده نمی‌شوند.
