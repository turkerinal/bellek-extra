# Rehber: ev ağı

Görev: ev ağındaki cihazları envantere al, riskli servisleri bul, değişiklikleri izle. Ev cihazlarında
(modem, kamera, akıllı priz) elle akışta üst seviye **kesif**tir; araç bu sınıflara aktif test yapmaz. Tek istisna
tam otomatik `guvenlik ev`'dir (aşağıda). Tarama yalnız kullanıcı isteyince çalışır, zamanlanmış görev kurma.

## Tam otomatik (`guvenlik ev`)

Kullanıcı "ağımı tara", "tam otomatik", "cihazlarımı bilmiyorum" derse elle keşif/kayıt/yetki adımları yerine tek
komut: `guvenlik ev`. Akış ve sınırlar AGENTS.md bölüm 11'dedir. Özet:

- Ağın çıkış noktasını (modem MAC'i) bulur; ilk çalıştırmada **tek blanket onay** ister (o MAC'e bağlanır, başka
  ağda düşer), sonra sormaz. Onayı sen veremezsin; kafe/iş ağında reddedilince ısrar etme.
- Cihazları kendi bulup MAC kimliğiyle **sormadan** kaydeder, hepsini salt okunur tarar, sonra modem/kamera/IoT/
  telefon dahil her web panelinde aktif test yapar. Bu kaldırma yalnız `ev`dedir; aşağıdaki elle akış eski kurallara
  (modem/IoT aktif teste kapalı) uyar.
- **Yalnız bulguları** en içten (veri/yedek, hesap/parola) en dışa (modem) doğru 6 katmanlı tek rapora yazar:
  `ev-rapor.md`. Rapor düzeltme/öneri yazmaz (düzeltmeyi başka bir modele verebilirsiniz).
  Ağdan görülemeyen veri/hesap katmanları "temiz" değil **"bakılamadı"**; rapor kullanıcıya kısa sorular sorar.
- Sonradan bağlanan cihaz raporda "yeni" görünür. Rastgele Wi-Fi adresli telefon yeniden bağlanınca yeni cihaz gibi
  görünebilir (rapor açıklar). Bilerek açık panel (ör. OpenChamber) için öneri "kapat" değil "güvenli kıl".
- `guvenlik ev --sifirla`: blanket onayı geri alır ve çıkar (tarama yapmaz). Yeni eve taşındıysanız önce bunu,
  sonra yeni ağda `guvenlik ev` çalıştırın.

## Keşif

- [ ] Kapsam: `guvenlik kapsam ekle 192.168.1.0/24 --seviye kesif --not "ev ağı"` (sahibinin onayını
      ister). Alt ağı kullanıcıyla doğrula: `ip route` çıktısındaki `scope link` satırı.
- [ ] `guvenlik ag kesfet`: nmap varsa `-sn`, yoksa yerleşik TCP yoklaması kullanılır. İkisi de root'suz
      çalışır. MAC adresleri `ip neigh`ten gelir.
- [ ] Listeyi kullanıcıyla gözden geçir. Tanınmayan cihaz var mı? Üretici boşsa MAC'in ilk üç baytını kullanıcı
      modem arayüzünde arayabilir.
- [ ] Kullanıcının kendi cihazlarını kaydet: `guvenlik cihaz ekle <ad> --sinif modem|iot|telefon|.. --ip <ip>`. Kayda IP
      değil MAC yazılır; her cihazı sahibi onaylar. Misafir ve başkasına ait cihazları ekleme.
- [ ] "MAC rastgele görünüyor" uyarısı çıkarsa cihazın bu ağ için sabit adres kullanması gerekir; yoksa tanınmaz.

## Port/servis taraması

- [ ] Tek komut: `guvenlik ag denetle` keşfi, kayıtlı cihazların taramasını, zayıf ayar denetimini ve farkı birlikte yapar.
- [ ] `guvenlik ag tara`: MAC ile kayıtlı ve o an ağda görünen cihazlar (`--yerel`: bu makine de). Tek cihaz: `--cihaz <ad>` ya da kayıtlı
      cihazın şu anki IP'siyle `--host <ip>`. Derin tarama (`--derin`, tüm portlar) uzun sürer ve tek cihaz ister.
- [ ] Önce şunlara bak:
  - **Telnet (23), FTP (21):** şifresiz. Kapatılmalı.
  - **Kimliksiz Docker (2375), Redis, MongoDB, Elasticsearch, Memcached:** kritik/yüksek; yalnız localhost'u
    dinlemeli.
  - **RDP (3389), VNC (5900):** yalnız VPN arkasından erişilmeli.
  - **SMB (445/139):** misafir erişimi ve SMBv1 kapalı olmalı, imzalama açık olmalı.
  - **UPnP (1900/5000/49152), TR-069 (7547):** modemde UPnP'yi ve uzaktan yönetimi kapatmayı öner.
  - **Yönetim paneli HTTP üzerinden:** parola şifresiz gider. HTTPS ya da yalnız kablolu erişim öner.

## Zayıf ayar denetimi

Port taramasının ardından kendiliğinden çalışır ve yalnız okur. Parola denenmez.

- **Varsayılan parola riski:** marka tanındı demektir, parola denendi demek değildir. Kullanıcıya fabrika ya da etiketteki
  parolayı değiştirip değiştirmediğini sor. Değiştirdiyse `isaretle <id> kabul --not ".."`.
- **Parolasız panel:** kullanıcı kendi tarayıcısında açıp doğrulasın; sen panelde bir şeye basma.
- **UPnP yönlendirmesi:** hangi cihazın hangi portu internete açtığını sor. Tanınmıyorsa modemden silinmeli ve UPnP kapatılmalı.
- **SSH, SMB:** zayıf algoritma ve SMBv1 çoğu cihazda ürün yazılımı güncellemesiyle ya da ayardan kapanır.
- "Bakılamadı" temiz demek değildir; cihaz açıkken yeniden dene.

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

- [ ] `ag denetle` sonundaki fark (ya da `guvenlik ag fark`): yeni ve kaybolan cihaz, port, servis sürümü, yeni bulgu. Farklı
      araç ya da derinlikle yapılan taramalar karşılaştırılmaz.
- [ ] Yeni bilinmeyen cihaz görülürse kullanıcıya bildir. Modemden engelleme ve Wi-Fi parolasını değiştirme öner.

## Root gerektirenler

`nmap -sS`, `-O`, `arp-scan` ve UDP taraması root ister. Bunları **çalıştırma**. Gerekirse komutu kullanıcıya
yaz ve kendisinin çalıştıracağını belirt.
