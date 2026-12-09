---
name: guvenlik
description: Kendi uygulamaların ve ev ağın için güvenlik taraması, zafiyet ve açık bulma, pentest/sızma testi, açık port ve ev ağı cihaz denetimi, gizli anahtar sızıntısı, kaynak koduna dayalı güvenlik denetimi ve bulguların düzeltilmesi (security scan, security audit, code audit, vulnerability, pentest) — `guvenlik` CLI'ı ile.
---

# guvenlik

`guvenlik` CLI'ı kod, web, ev ağı ve yerel makine taramalarını kapsam bekçisiyle yapar. Çıktı kısa özettir;
ayrıntı koşu klasöründeki `rapor.md` ve `ham/` dosyalarındadır. Tam veri için `--json`.

## İş akışı

1. `guvenlik araclar` — hangi araçlar var. Eksikse `guvenlik araclar --kur-komutu` çıktısını kullanıcıya
   göster; **sudo'yu sen çalıştırma**, kullanıcı kendisi kurar. Araç yoksa adım "atlandı" olur, sorun değil.
2. `guvenlik kapsam liste` — hedef kapsamda mı? Değilse kullanıcıya sor, onay verirse:
   `guvenlik kapsam ekle <hedef> --seviye pasif|kesif|aktif [--not ..]`.
3. Tarama:
   - `guvenlik kod <dizin> [--hizli]` (kapsam gerekmez)
   - `guvenlik web <url> [--seviye kesif]` · aktif: `--seviye aktif --onay [--parametre ad]`
   - `guvenlik ag kesfet [--cidr ..]` → `guvenlik ag tara [--host ..]` → `guvenlik ag fark`
   - `guvenlik yerel`
4. `guvenlik bulgular [--ciddiyet orta+]` → `guvenlik goster <id>`; yanlış pozitifi ayır:
   `guvenlik isaretle <id> yanlis-pozitif|kabul --not ".."`.
5. Kullanıcı isterse: `guvenlik bellege --esik yuksek` (açık bulgular bellek görevi olur; ikinci kez yazılmaz).

## Kaynak öncelikli denetim (araç taramasının bulamadığı mantık açıkları)

Güvenlik sorusu ya da odaklı incelemede yalnız `saldiri-siniflari.md` / `alan/*.md` içindeki ilgili bölümü oku.
Kullanıcı açıkça kod tabanını denetlemeyi, pentest ya da rapor isterse `denetim.md`'yi oku ve izle:
`guvenlik denetim baslat <dizin>` → alt ajanlara `denetim istem ...` dosyaları → `isle`/`karar`/`elestirmen`
→ `guvenlik denetim rapor`. Avcı kendi adayını doğrulamaz; hedef kodu yalnız `guvenlik kum -- <komut>` içinde
çalışır (ağ yok, salt okunur, sınırlı). Kum yoksa çalıştırma: aday `dogrulama-gerekli` kalır.

## Kesin kurallar

- **Kapsam:** Yalnız kullanıcıya ait ya da yazılı izinli hedefler. Kapsamı kendi kararınla genişletme;
  genel IP/alan adı için (`--genel`) kullanıcı sahipliği açıkça beyan etmeli. Bekçi reddederse etrafından
  dolaşma (curl, nmap'i doğrudan çalıştırma yok).
- **Seviye:** varsayılan `pasif`. `kesif` port/servis tarar. `aktif` (sqlmap, nikto, dizin kaba kuvveti)
  yalnız kullanıcı o çalıştırma için açıkça "evet" dediğinde, `--onay` ile. Modem ve IoT cihazlarında `aktif`
  kullanma.
- **PoC sınırı:** açığı kanıtla, sömürme. Veri silme/değiştirme, hesap ele geçirme, DoS, kalıcılık yok.
  Kanıt en küçük zararsız istek olmalı.
- **Sırlar:** sır değerini sohbete, göreve, commit iletisine yazma. Kanıtta bilinen belirteç biçimleri (AWS,
  GitHub, Telegram, özel anahtar…) maskelenir (ilk 4 karakter + `…`); genel bir parola/DSN değeri maskesiz
  olabilir, paylaşmadan önce `guvenlik goster` çıktısına bak.
- **Yoksayma:** testlerdeki kasıtlı sahte anahtarlar için proje kökündeki `.guvenlik-yoksay` dosyasını kullan
  (her satır bir desen, `tests/` gibi); bulguları tek tek yanlış-pozitif işaretlemek yerine.
- **Döngü bekçisi:** aynı komutu aynı hedefe 3 kez sonuçsuz çalıştırma; dur, kullanıcıya kısa özet ver.
- Root gerektiren taramayı (nmap -sS/-O, arp-scan) önerebilirsin ama çalıştırma.

## Rehberler (yalnız o iş yapılırken oku)

Paket klasöründeki `rehber/` altında (`guvenlik --help` çalışıyorsa paket yolu sarmalayıcıdadır):

- `kod.md` — kod bulgularını önceliklendirme, yanlış pozitif, sır döndürme
- `web.md` — OWASP Top 10 kontrol listesi, seviyeler
- `ag.md` — ev ağı: modem, UPnP, WPS, varsayılan parola, IoT ayrı ağı, fark takibi
- `yerel.md` — yerel makine sıkılaştırma
- `bulgu-dogrulama.md` — bulguyu doğrulama, sömürmeden kanıt, ciddiyet ölçeği
- `denetim.md` — tam denetim akışı, profiller, kaçınılacaklar
- `saldiri-siniflari.md` — 9 çekirdek sınıf; alana özgü ekler `alan/` altında
- `duzeltme.md` — düzeltme döngüsü

## Düzeltme döngüsü

1. `guvenlik duzelt <id>` → dosya, satır, öneri, doğrulama komutu.
2. Düzeltmeyi yap (ya da kullanıcı onayıyla `guvenlik duzelt <id> --devret` önerisindeki `bellek devret`).
3. Projenin testlerini çalıştır.
4. `guvenlik yeniden <koşu>` — görülmeyen bulgular `duzeltildi` olur; araç bu kez çalışmadıysa karşılaştırılmaz.
5. Kullanıcıya kısa özet: ne düzeldi, ne açık kaldı, rapor yolu.
