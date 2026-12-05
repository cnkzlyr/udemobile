# Avukat Asistanı v2 — Tam Otomatik UYAP / UETS → Drive → Notion → TickTick

Gemini önerisinin üzerine kurulu; farkları **kalın**.

## 1. İlke: her katmanın tek görevi var
| Katman | Görevi | Ne YOK |
|---|---|---|
| Google Drive | Tek kanonik evrak arşivi (UYAP + UETS + taslaklar) | Görev, durum |
| Notion | Dosya defteri: sütunlar + sayfa içi kronolojik log | Dosya kopyası (yalnız Drive linki) |
| TickTick | Yalnızca "ne yapacağım, ne zamana kadar" | Dosya kartı, arşiv |
| **Yerel SQLite (defter.py)** | **Tekilleştirme anahtarları (barkod, evrak_id), son tarama zamanları** | — |

## 2. Toplayıcılar (7/24, imza takılı Windows PC'de)
1. **UETS toplayıcı** — Gmail'e "Yeni Elektronik Tebligat" düştüğü anda (Gmail push / 2 dk IMAP) tetiklenir;
   UETS'e e-imza (PIN işletim sistemi kasasında) ile girer, EYP'yi indirir. E-imza yoksa Telegram'dan
   "📱 Mobil imza ile gir" butonu (mobil imza her girişte telefon onayı ister → tam otomatik OLAMAZ).
2. **UYAP toplayıcı** — Avukat Portal'a e-imza ile 2 saatte bir: dosya listesi (dosyalar.xlsx yerine canlı),
   her açık dosyanın evrak + safahat listesi; **yeni evrak_id görülünce** indirilir.
3. **Drive arşivi** — her evrak: `UYAP_Arsiv/<Yargı>/<Birim> - <Esas>/{01_Tebligat,02_Evrak,03_Taslak}/`
   Android'de symlink yok → **Drive kısayolu (application/vnd.google-apps.shortcut)** ile
   `Müvekkiller/<Ad>/` altında aynı klasöre bağlantı; kopya yok.

## 3. Sınıflandırıcı (LLM, uyap_ai.py)
Girdi: evrak metni (PDF/UDF→metin). Çıktı (JSON, şema doğrulamalı):
`evrak_turu, ozet, cikan_isler[{is, yasal_dayanak, sure_gun|sure_tarih, sure_turu: kesin/düzenleyici, kimden}], guven`
- **guven < 0.8 veya süre okunamadı → görev "📥 Tebligat & Evrak İnceleme"ye düşer, en kısa makul süreyle** (otomatik karar yok).
- Kural tablosu LLM'i denetler (ör. "cevap dilekçesi tebliği" → HMK 136/2 hafta; "gerekçeli karar" hukuk→istinaf 2 hafta,
  ceza→CMK 273 7 gün; "ödeme emri" → İİK 62 7 gün; "bilirkişi raporu" → HMK 281 2 hafta). Uyuşmazsa inceleme listesine.

## 4. Süre motoru (Gemini'den farkı)
- e-Tebligat: ulaşma + 5 gün = tebliğ; süre ertesi gün başlar (7201 s.K. 7/a, HMK 92).
- Son gün tatil/hafta sonu → ilk iş günü (HMK 93). **Resmî tatil + arife yarım günü takvimi.**
- **Adli tatil (20 Tem–31 Ağu): HMK sürelerinde son gün tatile denk gelirse 1 Eylül + 1 hafta (HMK 104); ceza/icra/acele işlerde uygulanmaz.**
- **İki tarih: `dueDate` = iç son gün (yasal son günden 2 iş günü önce), içerikte yasal son gün. Hatırlatma -2g, -3s.**

## 5. TickTick düzeni (oluşturuldu)
Grup **⚖️ Hukuk Eylem**:
- 📥 Tebligat & Evrak İnceleme — içeriği okunmamış/emin olunamamış her şey (triage)
- 🔴 Kesin Süreli İşler — **Kanban:** Yapılacak → Taslak Hazır → İmzaya/UYAP'a Hazır → Sunuldu (UYAP teyidi)
- 📝 Ara Karar & Tensip — süreli ara karar, tensip, gider/delil avansı, tanık listesi
- 🏛️ İcra İşleri — ödeme/icra emri itirazı, haciz, satış, şikâyet
- ⚖️ Duruşmalar — tarih/saat + hazırlık kontrol listesi (checklist)
- 📞 Müvekkil & Genel Takip — süresiz işler
Etiketler: `#uets #uyap #arakarar #tensip #icra` + müvekkil etiketi (`#cmk_ad` kuralı korunur).

Görev biçimi: başlık = eylem + birim + esas; içerik = muhatap/rol, ne geldi (özet), çıkan iş + dayanak,
süre hesabı (ulaşma → tebliğ → yasal son gün → iç son gün), Notion linki; ekler = gelen PDF + taslak .docx/.udf.

## 6. Kapanış döngüsü (**Gemini'de yok**)
- UYAP toplayıcı, ilgili dosyada avukat tarafından sunulmuş dilekçe görürse görevi "Sunuldu" sütununa alır,
  Telegram'dan "✅ Tamamla" sorar (uyap_kontrol.yapilan_islem_tespiti). Kör kapatma yok.
- Her sabah 08:30 Telegram özeti: bugün/yarın biten süreler, süresi geçmiş açık işler, imza bekleyen taslaklar.
- Her olay Notion dosya sayfasına 1 satır log: `GG.AA.YYYY | Kaynak | Evrak | Özet | Çıkan iş (son gün) | Drive ↗`.

## 7. Nerede çalışır
E-imza fiziksel token + PIN ister → **imza takılı, sürekli açık Windows PC** (zamanlanmış görev / servis).
Bulut (Apps Script) yalnızca Gmail tetikleyicisi + Telegram köprüsü. PIN ve anahtarlar Windows Kimlik
Bilgileri Yöneticisi / `keyring`'de; kodda, .env'de düz metin ve sohbetlerde DEĞİL.

## 8. Yol haritası
1. Süre motoru modülü (`sure_motoru.py`) + birim testleri (tatil, adli tatil, e-tebligat).
2. UETS toplayıcıyı e-imza ile Windows'a taşı (mevcut uets_downloader.py + uyap_kontrol.imza).
3. UYAP evrak-id farkı toplayıcı (udemobile/asistan/moduller/evrak, uyap-evrak-indirici köprüsü).
4. Sınıflandırıcı + kural tablosu; düşük güven → inceleme listesi.
5. Eski "mahkeme listesi + dosya kartı" kodunu (sync_uyap_excel TickTick kart adımı) kapat.
