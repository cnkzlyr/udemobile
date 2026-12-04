# Dosya defterini (ve sonra tüm sistemi) Plesk hostinge taşıma

Dosya defteri bugün tablette tek bir dosyada durur: `veri/defter.db` (SQLite). Kod veritabanından bağımsızdır;
**tek bir ayar** (`DEFTER_URL`) değiştirerek Plesk'teki MySQL/MariaDB'ye geçer. Tablolar orada kendiliğinden
oluşturulur.

## 1. Plesk'te veritabanı açın (bir kez, 5 dakika)

1. Plesk > **Veritabanları** > **Veritabanı Ekle**
   - Veritabanı adı: örn. `avukat`
   - Tür: **MariaDB/MySQL**
   - Kullanıcı adı ve güçlü bir şifre belirleyin
2. Aynı ekranda kullanıcının **Erişim denetimi** ayarı: tabletten bağlanılacaksa "Uzak bağlantılara izin ver"
   (mümkünse yalnızca kendi IP'nize). Sistem Plesk sunucusunda çalışacaksa "Yalnızca yerel" yeterli.
3. Sunucu adresi ve port Plesk'te yazar (genelde alan adınız ve `3306`).

## 2. Tabletteki defteri oraya taşıyın

```bash
pip install pymysql
asistan defter tasi "mysql+pymysql://KULLANICI:SIFRE@SUNUCU:3306/avukat?charset=utf8mb4"
```

Taşıma, hedef tablolar **boşsa** yapılır (var olan veri ezilmez). Bitince `.env` dosyasına ekleyin:

```
DEFTER_URL=mysql+pymysql://KULLANICI:SIFRE@SUNUCU:3306/avukat?charset=utf8mb4
```

Bundan sonra sistem nerede çalışırsa çalışsın (tablet ya da sunucu) aynı deftere yazar.
`asistan durum` "Plesk/uzak veritabanı" göstermelidir.

> Şifrede `@ : / ?` gibi işaretler varsa yüzde kodlamasıyla yazın (`@` → `%40`).

## 3. Tüm sistemi Plesk sunucuda 7/24 çalıştırmak

Sistem sunucuya hazır yazılmıştır: Termux'a özgü yollar yalnızca tablette kullanılır, ayarlar `.env`'den gelir,
duruşmalar takvimden internet adresiyle okunur. Arka planda UETS tekrar OTP isterse ve Gmail IMAP erişilemezse,
sistem otomatik olarak **Telegram üzerinden sizden OTP ister** (`.env` içinde `TELEGRAM_BOT_TOKEN` ve `TELEGRAM_CHAT_ID` tanımlıysa).

| Parça | Sunucuda |
|---|---|
| TickTick, Notion, Telegram, takvim, dosya defteri, UYAP listesi | Sorunsuz (yalnızca internet) |
| UETS indirme | Görünmez (headless) Chromium gerekir: **VPS / sanal sunucu** ya da Docker desteği olan Plesk |
| EYP ek gönderimi (SMTP) | `.env` içinde Gmail App Password (`GMAIL_APP_PASS`) **veya** Plesk kendi e-posta hesabınız (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`) |
| UYAP listesini yükleme | Listeyi tablete indirip sunucudaki `downloads/` klasörüne bırakmak |

Sunucuda tek komutla kurulum (SSH ile, bir kez):

```bash
git clone https://github.com/cnkzlyr/avukatasistan ~/avukatasistan && cd ~/avukatasistan
cp /yol/.env .env && chmod 600 .env   # DEFTER_URL, TICKTICK_*, SMTP_*/GMAIL_*, TELEGRAM_* içermeli
bash plesk_kur.sh
```

Plesk e-postası kullanmak isterseniz `.env` dosyasına şu satırları ekleyebilirsiniz:

```
SMTP_HOST=mail.alanadiniz.com
SMTP_PORT=465
SMTP_USER=asistan@alanadiniz.com
SMTP_PASS=posta_sifreniz
```

### Çalıştırma Seçenekleri

1. **Plesk > Zamanlanmış Görevler (Cron)** ile her 20-30 dakikada bir (kilit korumalıdır, çakışma olmaz):

```bash
cd ~/avukatasistan && .venv/bin/python asistan.py izle --bir-kez --headless >> ~/avukatasistan/izleyici.log 2>&1
```

2. **7/24 Sürekli Servis (`systemd`)** — önerilen (UETS oturumunu 3 dakikada bir pingler, OTP neredeyse hiç gerekmez):

```ini
[Unit]
Description=Avukat Asistani 7/24 Izleyici
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/var/www/vhosts/alanadiniz.com/avukatasistan
ExecStart=/var/www/vhosts/alanadiniz.com/avukatasistan/.venv/bin/python izleyici.py --headless --uets-dk 20 --denetim-dk 120
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
```

Böylece tablet kapalıyken de tebligatlar, EYP ekleri, mükerrer/eksik denetimi ve takvim çalışır; Telegram bildirimleri aynı kalır.
