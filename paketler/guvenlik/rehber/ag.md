# Rehber: ev ağı

Görev: ev ağındaki cihazları envantere al, riskli servisleri bul, değişiklikleri izle. Ev cihazlarında
(modem, kamera, akıllı priz) üst seviye **kesif**tir. Aktif tarama bu cihazları kilitleyebilir.

## Keşif

- [ ] Kapsam: `guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif --not "ev ağı"`. Alt ağı kullanıcıyla
      doğrula: `ip route` çıktısındaki `scope link` satırı.
- [ ] `guvenlik ag kesfet`: nmap varsa `-sn`, yoksa yerleşik TCP yoklaması kullanılır. İkisi de root'suz
      çalışır. MAC adresleri `ip neigh`ten gelir.
- [ ] Listeyi kullanıcıyla gözden geçir. Tanınmayan cihaz var mı? Üretici boşsa MAC'in ilk üç baytını kullanıcı
      modem arayüzünde arayabilir.

## Port/servis taraması

- [ ] `guvenlik ag tara` (envanterdeki kapsam içi tüm cihazlar) ya da `--host <ip>`. Derin tarama (`--derin`,
      tüm portlar) uzun sürer. Yalnız tek cihaz için kullan.
- [ ] Önce şunlara bak:
  - **Telnet (23), FTP (21):** şifresiz. Kapatılmalı.
  - **Kimliksiz Docker (2375), Redis, MongoDB, Elasticsearch, Memcached:** kritik/yüksek; yalnız localhost'u
    dinlemeli.
  - **RDP (3389), VNC (5900):** yalnız VPN arkasından erişilmeli.
  - **SMB (445/139):** misafir erişimi ve SMBv1 kapalı olmalı, imzalama açık olmalı.
  - **UPnP (1900/5000/49152), TR-069 (7547):** modemde UPnP'yi ve uzaktan yönetimi kapatmayı öner.
  - **Yönetim paneli HTTP üzerinden:** parola şifresiz gider. HTTPS ya da yalnız kablolu erişim öner.

## Modem denetim listesi (kullanıcıyla, arayüzde)

- [ ] Yönetici parolası varsayılan değil mi? (Etikettekiyle aynıysa değiştirilmeli.)
- [ ] Uzaktan (WAN) yönetim kapalı mı?
- [ ] WPS kapalı mı? (PIN saldırısına açıktır.)
- [ ] Wi-Fi WPA2-AES ya da WPA3 mü? TKIP/WEP kapalı mı?
- [ ] UPnP gerekmiyorsa kapalı mı? Port yönlendirme listesinde bilinmeyen kural var mı?
- [ ] Ürün yazılımı güncel mi?
- [ ] IoT cihazları için **misafir/ayrı ağ** önerilir. Kamera ve akıllı priz bilgisayarlarla aynı ağda
      olmamalıdır.
- [ ] DNS ayarı beklenen sunucuyu mu gösteriyor? (DNS ele geçirme belirtisi.)

## Değişiklik takibi

- [ ] Her taramadan sonra `guvenlik ag fark`: yeni cihaz, kaybolan cihaz, yeni ve kapanan portlar.
- [ ] Yeni bilinmeyen cihaz görülürse kullanıcıya bildir. Modemden engelleme ve Wi-Fi parolasını değiştirme öner.

## Root gerektirenler

`nmap -sS`, `-O`, `arp-scan` ve UDP taraması root ister. Bunları **çalıştırma**. Gerekirse komutu kullanıcıya
yaz ve kendisinin çalıştıracağını belirt.
