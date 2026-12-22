# bellek servisi

bellek kasasını 15 dakikada bir denetleyen systemd kullanıcı zamanlayıcısı. Turlar arasında çalışan süreç yoktur.
Yalnız Python standart kütüphanesi kullanır. bellek 0.133.0 ve sonrası Linux'ta kendiliğinden kurar.

Kapatmak: `./bellek extra kapat bellek-servis`. Yeniden açmak: `./bellek extra ac bellek-servis`.

## Bir turda ne yapar

1. **Denetim:** doctor, senkron, gece denetimi, motor hataları ve systemd birimleri. Düşen denetim de hatadır.
2. **Güvenli onarım:** `bellek sync`, gece denetimini ya da etkin birimi yeniden başlatma (6 saatte en çok bir).
3. **Yedek:** günde bir yedek alır ve açıp doğrular; son 7 yedek `~/.local/state/bellek-servis/yedek` altında kalır.
4. **Ek paketler:** `bellek extra kur` ile kurulmuş paketleri günceller (`ek_paket_guncelleme`).
5. **Bildirim:** `telegram-yonlendirici` kurulu ve eşleşmişse yeni hatayı, onarımı, düzelmeyi ve günlük özeti
   Telegram'a yazar. Telegram yoksa bu bir hata değildir: iletiler yalnız günlüğe yazılır, kuyrukta birikmez.

## Varsayılan kapalı olanlar

`~/.config/bellek-servis/ayar.json` ile açılır:

| Ayar | Ne yapar |
| --- | --- |
| `"teshis_zinciri": ["opencode", "claude:sonnet", "agy"]` | İkinci turda da süren hatayı salt okunur bir ajana inceletir (günde en çok 3). Sorun metinleri o modele gider ve kota harcar. |
| `"otomatik_guncelleme": true` | Yeni motor sürümünü ajan oturumu açılmasa da arar. Yalnız resmi depodaki sürüm sormadan kurulur; duman testi düşerse geri alınır. |

Öteki alanlar: `bellek_servis/ayar.py`.

## Ayrıntılar

- Gönderilemeyen ileti kuyrukta kalır (ilk 5 ve son 25). Gönderim 1 saati ve 4 turu aşarsa birim başarısız olur.
  Kendi `hata-bildir@.service` şablonunuz varsa `OnFailure` onu çağırır.
- `durum.json` atomik yazılır, `.bak` kopyası tutulur; bozuk dosyada önce kopya denenir.
- Sürüm haberi: motorun ve çalışan Telegram botunun sürümü değişince bir kez bildirilir.
- Bellek: bir turun tepe kullanımını `bellek doctor` belirler; git geçmişi uzun kasalarda 1,5 GB'a yaklaşabilir.
  Birim 2 GB ile sınırlıdır.

Komutlar: `python3 -m bellek_servis kur|durum|tur|kaldir`. Test: `python3 -m unittest discover -t . -s tests -q`.
