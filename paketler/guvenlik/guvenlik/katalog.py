"""Güvenlik tekniği kataloğu ve niyet eşleştirme (hackingtool fikrinden, MIT).

Katalog yalnız bu paketin gerçekten yapabildiği işleri listeler: her giriş bir `guvenlik` komutuna ve çoğu kez
yerleşik ya da isteğe bağlı resmi depodaki bir araca bağlıdır. Desteklenmeyen ya da paket dışında çalıştırılması
gereken araçlar önerilmez: kapsam bekçisi olmadan araç çağırmak yasaktır. Niyet eşleştirme deterministiktir;
model çağrısı ve ağ isteği yapmaz (hackingtool'un `/ai` katmanının çevrimdışı karşılığı).
"""

import re

from . import temiz

KATEGORILER = ("kesif", "ag", "web", "kod", "cihaz", "rapor")

# Her giriş: id, ad, kategori, etiketler (Türkçe+İngilizce eşanlamlılar), ne, komut, seviye, arac, onay, with
# alanları: guvenlik CLI'sının kısa çıktı ve JSON'u için.
KATALOG = (
    {
        "id": "operasyon", "ad": "Katmanlı tam operasyon", "kategori": "rapor", "seviye": "karışık",
        "etiketler": ("operasyon", "hepsi", "tum", "tüm", "katman", "zincir", "kill chain", "vps", "sunucu",
                      "otomatik", "baştan sona", "bastan sona", "veri", "hesap", "cihaz", "internet", "engagement"),
        "ne": "Bu makine, veri/hesap katmanı, USB cihazları, verilen kod dizinleri, kapsamdaki uzak URL'ler ve "
              "istenirse ev ağını tek operasyonda toplar; bulguları veri→hesap→cihaz→servis→ağ→modem katmanlarına "
              "ve erişim zincirine bağlar.",
        "komut": "guvenlik operasyon baslat [--dizin <dizin>]... [--url <url>]... [--ag]",
        "arac": None, "onay": "kısmen",
    },
    {
        "id": "veri", "ad": "Veri ve hesap katmanı denetimi", "kategori": "cihaz", "seviye": "yerel",
        "etiketler": ("veri", "hesap", "parola", "anahtar", "ssh", "id_rsa", "authorized_keys", "known_hosts",
                      "git-credentials", "netrc", "aws credentials", "geçmiş", "gecmis", "history", "yedek",
                      "yedekler", "dosya izni", "izin", "gizli anahtar", "credential"),
        "ne": "Ev klasöründe düz metin kimlik bilgisi dosyalarını, özel anahtar izinlerini/parolasızlığını, kabuk "
              "geçmişindeki sır kalıplarını ve ayar klasörü izinlerini salt okunur denetler; sır değerini yazmaz.",
        "komut": "guvenlik veri", "arac": "yerleşik + ssh-keygen", "onay": "hayır",
    },
    {
        "id": "kanit", "ad": "Kanıt toplama (kare, ekran, dosya)", "kategori": "rapor", "seviye": "kesif",
        "etiketler": ("kanit", "kanıt", "kanitla", "kanıtla", "kamera", "kare", "fotoğraf", "fotograf", "ekran",
                      "ekran goruntusu", "ekran görüntüsü", "vnc", "smb", "ftp", "snapshot", "firmware", "apk",
                      "şüpheli uygulama", "supheli uygulama", "dogrula", "doğrula", "erişim", "erisim",
                      "gorev", "göster", "stream", "rtsp"),
        "ne": "Açık bulunan bir hedefin gerçekten erişilebilir olduğunu dosyayla kanıtlar: kamera karesi, VNC ekran "
              "görüntüsü, FTP/SMB dosya listesi/örneği, açık HTTP sayfası, USB Android cihazda yama metni + ekran "
              "görüntüsü + şüpheli APK envanteri/sha256. Yalnız anonim, salt okunur erişim; parola denemez.",
        "komut": "guvenlik kanit topla --cihaz <ad> | --host <ip> | --usb <seri>  ·  guvenlik kanit liste|goster|dogrula",
        "arac": "yerleşik + ffmpeg/smbclient/adb (isteğe bağlı)", "onay": "hayır (ağ hedefi kapsamda olmalı)",
    },
    {
        "id": "parola", "ad": "Zayıf/varsayılan parola denemesi", "kategori": "ag", "seviye": "aktif",
        "etiketler": ("parola", "parola dene", "zayif parola", "zayıf parola", "varsayilan parola", "varsayılan parola",
                      "default password", "admin admin", "root root", "brute", "deneme", "giris", "giriş"),
        "ne": "Kayıtlı cihazın bildirilmiş servisinde sabit kısa varsayılan kullanıcı adı-parola çiftlerini yavaş ve "
              "sınırlı dener (HTTP, SSH, FTP, Telnet, SMB, RTSP); kilitlemede ya da ağ hatasında durur, başarıyı "
              "maskeli kanıtla gösterir; parola değerini rapora yazmaz.",
        "komut": "guvenlik parola <servis>  # önce yetki ver <cihaz> --tur parola-dene --servis <servis>",
        "arac": "yerleşik + sshpass/smbclient (isteğe bağlı)", "onay": "evet (servis + süreli parola-dene yetkisi)",
    },
    {
        "id": "komut", "ad": "Cihazda komut çalıştırma", "kategori": "cihaz", "seviye": "aktif",
        "etiketler": ("komut", "komut calistir", "komut çalıştır", "ssh", "telnet", "kabuk", "shell", "cihaza gir",
                      "cihaz komutu", "oturum", "sikilastir", "sıkılaştır"),
        "ne": "Kayıtlı cihaza kimlik doğrulamalı SSH/Telnet oturumuyla komut çalıştırır; tehlikeli komutlar güçlü "
              "yetki ister. Parola yalnız ortam değişkeninden ya da 0600 dosyadan okunur, çıktı kanıt olarak saklanır.",
        "komut": "guvenlik komut dene|bilgi|calistir <servis> --kullanici <ad> --parola-ortam AD  # cihaz-komut yetkisi",
        "arac": "sshpass (SSH) + yerleşik (Telnet)", "onay": "evet (servis + süreli cihaz-komut yetkisi)",
    },
    {
        "id": "onar", "ad": "Onarım ve yeni amaç planı", "kategori": "cihaz", "seviye": "karışık",
        "etiketler": ("onar", "onarim", "onarım", "sikilastir", "sıkılaştır", "openwrt", "firmware", "eski modem",
                      "ev sunucusu", "ev-sunucusu", "yeniden kullan", "donustur", "dönüştür", "eski telefon",
                      "eski android", "geri al", "rollback", "plan"),
        "ne": "Eski/güvensiz cihazı güvenli hale getirme ya da yeni amaçla kullanma planı üretir (sikilastir, openwrt, "
              "ev-sunucusu, sunucu, ozet); yedekle-uygula-geri al düzeniyle çalışır, firmware/sysupgrade adımı "
              "dosya+sha256 verilene kadar elle onay ister.",
        "komut": "guvenlik onar plan|bilgi|uygula <servis> --amac sikilastir|openwrt|ev-sunucusu|sunucu|ozet",
        "arac": "cihaz-komut oturumu + adb (isteğe bağlı)", "onay": "uygulama evet (cihaz-komut yetkisi; güçlü adım elle)",
    },
    {
        "id": "ikili", "ad": "İkili dosya, APK ve firmware denetimi", "kategori": "kod", "seviye": "yerel",
        "etiketler": ("ikili", "binary", "elf", "pe", "mach-o", "apk", "android", "mobil", "firmware", "imaj",
                      "tersine muhendislik", "tersine mühendislik", "reverse", "checksec", "pie", "nx", "relro",
                      "canary", "gömülü anahtar", "gomulu anahtar", "gizli anahtar", "rizin", "binwalk", "jadx",
                      "decompile", "decompiler", "ikili analiz"),
        "ne": "Bir ikili/APK/firmware dosyasını salt okunur denetler: ELF korumaları (PIE, NX, RELRO, canary, RWX), "
              "içerikte gömülü sır kalıpları (değer yazılmaz), APK manifest/kaynak (jadx varsa), firmware imzaları "
              "(binwalk varsa).",
        "komut": "guvenlik ikili <dosya> [--firmware]", "arac": "yerleşik + rizin/binwalk/jadx (isteğe bağlı)",
        "onay": "hayır",
    },
    {
        "id": "varlik", "ad": "Uzak varlık keşfi", "kategori": "kesif", "seviye": "pasif",
        "etiketler": ("varlik", "varlık", "sunucu", "vps", "alan adi", "alan adı", "domain", "ssh config",
                      "known_hosts", "git remote", "asset", "envanter", "hedef bul", "hedef kesfi"),
        "ne": "Bu makinenin ssh/git/hosts ayarlarında geçen uzak sunucu ve alan adı adaylarını listeler (ağa istek "
              "atmaz, kapsama eklemez); kapsama ekleme onay ister.",
        "komut": "guvenlik varlik kesfet [--dizin <dizin>]...", "arac": "yerleşik", "onay": "hayır (ekleme onaylı)",
    },
    {
        "id": "ag-kesfet", "ad": "Ağ keşfi", "kategori": "kesif", "seviye": "kesif",
        "etiketler": ("ag", "ağ", "cihaz", "keşif", "kesif", "envanter", "ip", "mac", "ping", "arp", "subnet",
                      "ev agi", "ev ağı", "host", "discovery"),
        "ne": "Yerel alt ağdaki cihazları IP, MAC, üretici ve adlarıyla listeler; kayıtlı olmayanları eklemez.",
        "komut": "guvenlik ag kesfet", "arac": "nmap", "onay": "hayır",
    },
    {
        "id": "ag-tara", "ad": "Port ve servis taraması", "kategori": "ag", "seviye": "kesif",
        "etiketler": ("port", "servis", "acik port", "açık port", "nmap", "tara", "tcp", "ssh", "rdp", "vnc",
                      "port tarama", "servis tarama"),
        "ne": "Kayıtlı cihazlarda açık portları, servis sürümlerini ve salt okunur NSE betik sonuçlarını denetler.",
        "komut": "guvenlik ag tara --cihaz <ad> [--derin]", "arac": "nmap", "onay": "hayır",
    },
    {
        "id": "ag-zayif", "ad": "Zayıf ayar ve yönetim paneli", "kategori": "ag", "seviye": "kesif",
        "etiketler": ("modem", "panel", "upnp", "wps", "varsayilan parola", "varsayılan parola", "http basic",
                      "tls", "ssh", "iot", "kamera", "yonlendirici", "yönlendirici", "router"),
        "ne": "Kayıtlı cihazların yönetim panellerini, HTTP Basic'i, TLS'ini, SSH algoritmalarını ve UPnP'yi "
              "parola denemeden denetler; marka varsayılan parola riskini yazar.",
        "komut": "guvenlik ag denetle [--cihaz <ad>]", "arac": "yerleşik + nmap", "onay": "hayır",
    },
    {
        "id": "ev", "ad": "Ev ağı tam otomatik", "kategori": "ag", "seviye": "aktif",
        "etiketler": ("ev", "ev agi", "ev ağı", "tam otomatik", "kamera", "iot", "telefon", "katmanlı rapor",
                      "modem", "wifi", "wi-fi", "kablosuz"),
        "ne": "Ev ağını tanır, cihazları kendi bulup kaydeder, salt okunur tarar; bir kez verilen blanket onayla "
              "modem/IoT/telefon dahil web panellerinde aktif test yapar ve 6 katmanlı ev-rapor.md yazar.",
        "komut": "guvenlik ev", "arac": "nmap + web araçları", "onay": "evet (tek blanket onay, modem MAC'ine bağlı)",
    },
    {
        "id": "web-yerlesik", "ad": "Web başlık, çerez, CORS ve TLS", "kategori": "web", "seviye": "pasif",
        "etiketler": ("web", "site", "header", "başlık", "baslik", "çerez", "cerez", "cookie", "cors", "tls", "ssl",
                      "sertifika", "owasp", "http", "url", "uygulama"),
        "ne": "HTTP güvenlik başlıklarını, çerez bayraklarını, CORS yapılandırmasını ve TLS sertifika/sürümünü "
              "araç olmadan (yerleşik) denetler.",
        "komut": "guvenlik web <url> --seviye pasif", "arac": "yerleşik", "onay": "hayır",
    },
    {
        "id": "web-testssl", "ad": "Ayrıntılı TLS denetimi", "kategori": "web", "seviye": "kesif",
        "etiketler": ("tls", "ssl", "sertifika", "cipher", "protokol", "testssl", "şifreleme", "sifreleme", "https"),
        "ne": "TLS sürümleri, şifre paketleri, sertifika zinciri ve bilinen TLS zayıflıkları için testssl.sh çalıştırır.",
        "komut": "guvenlik web <url> --seviye kesif", "arac": "testssl", "onay": "hayır",
    },
    {
        "id": "web-nikto", "ad": "Sunucu ayarı ve bilinen dosyalar", "kategori": "web", "seviye": "aktif",
        "etiketler": ("nikto", "sunucu", "server", "yapilandirma", "yapılandırma", "bilinen dosya", "default file",
                      "web aktif", "aktif tarama"),
        "ne": "Nikto ile sunucu yapılandırmasını, eski bileşenleri ve açıkta kalan bilinen dosyaları denetler.",
        "komut": "guvenlik web <url> --seviye aktif  # önce guvenlik yetki ver <cihaz> --tur web-tarama",
        "arac": "nikto", "onay": "evet (servis + web-tarama yetkisi)",
    },
    {
        "id": "web-gobuster", "ad": "Açıkta kalmış yol ve dizin", "kategori": "web", "seviye": "aktif",
        "etiketler": ("dizin", "yol", "gobuster", "gizli dosya", "admin", "panel", "path", "directory", "brute",
                      "icerik kesfi", "içerik keşfi"),
        "ne": "Küçük yerleşik kelime listesiyle açıkta kalmış dizinleri ve yönetim yollarını arar.",
        "komut": "guvenlik web <url> --seviye aktif  # önce guvenlik yetki ver <cihaz> --tur web-tarama",
        "arac": "gobuster", "onay": "evet (servis + web-tarama yetkisi)",
    },
    {
        "id": "web-sqlmap", "ad": "SQL enjeksiyonu kanıtı", "kategori": "web", "seviye": "aktif",
        "etiketler": ("sql", "sqli", "enjeksiyon", "injection", "sqlmap", "parametre", "veritabani", "veritabanı"),
        "ne": "Tek bildirilen parametrede sqlmap ile zararsız kanıt arar (veri çekmez, veri değiştirmez).",
        "komut": "guvenlik web <url> --seviye aktif --parametre <ad>  # önce yetki ver --tur web-enjeksiyon",
        "arac": "sqlmap", "onay": "evet (servis + web-enjeksiyon yetkisi)",
    },
    {
        "id": "web-zap", "ad": "ZAP gezerek web denetimi", "kategori": "web", "seviye": "kesif/aktif",
        "etiketler": ("zap", "zaproxy", "dast", "gezerek", "baseline", "spider", "web tarama", "owasp zap"),
        "ne": "ZAP baseline (pasif) her zaman; aktif tarama yalnız süreli `riskli` yetkiyle çalışır.",
        "komut": "guvenlik web <url> --seviye kesif  # aktif: yetki ver --tur riskli",
        "arac": "zaproxy", "onay": "aktif için evet (riskli, süreli)",
    },
    {
        "id": "deney", "ad": "Deterministik enjeksiyon oracle'ı", "kategori": "web", "seviye": "aktif",
        "etiketler": ("deney", "oracle", "sqli", "sql enjeksiyon", "enjeksiyon", "zamanlama", "time based",
                      "yansima", "yansıma", "batch probe", "kanit", "kanıt", "deterministik"),
        "ne": "Kayıtlı cihazın bildirilmiş web servisinde sınırlı, deterministik GET denemeleriyle SQL enjeksiyonu, "
              "zamanlama tabanlı enjeksiyon ya da yansıma arar; veri değiştirmez, kanıt yükü üretir.",
        "komut": "guvenlik deney sqli|zamanlama|batch <url> --parametre <ad>  # önce yetki ver --tur web-enjeksiyon",
        "arac": "yerleşik", "onay": "evet (servis + web-enjeksiyon yetkisi)",
    },
    {
        "id": "yeniden-test", "ad": "Bulgu yeniden testi (negatif kontrollü)", "kategori": "rapor", "seviye": "yerel",
        "etiketler": ("yeniden test", "retest", "dogrulama", "doğrulama", "duzeltme dogrula", "düzeltme doğrula",
                      "kontrol", "negatif kontrol", "gecmis", "geçmiş", "verdict", "duzeltildi"),
        "ne": "Bir bulgunun düzeltilip düzeltilmediğini orijinal kanıtı silmeden yeni kayıtla belgeler; 'duzeltildi' "
              "için negatif kontrol ister ve istemezse 'belirsiz' kalır.",
        "komut": "guvenlik yeniden-test degerlendir|kaydet|gecmis|rapor <bulgu-id>",
        "arac": "yerleşik", "onay": "hayır",
    },
    {
        "id": "gurultu", "ad": "Hedef gürültü profili ve bütçe", "kategori": "ag", "seviye": "yerel",
        "etiketler": ("gurultu", "gürültü", "hiz", "hız", "profil", "sessiz", "dengeli", "agresif", "rate limit",
                      "hiz siniri", "hız sınırı", "butce", "bütçe", "geri cekilme", "429", "backoff"),
        "ne": "Tarama/deneme hızını sessiz/dengeli/agresif profille sınırlar; araç başına hız bayrağı, 429/503 geri "
              "çekilme, süre ve bayt bütçesi yardımcıları sunar.",
        "komut": "guvenlik gurultu [--profil sessiz|dengeli|agresif] [--arac <arac>]",
        "arac": "yerleşik", "onay": "hayır",
    },
    {
        "id": "kod-sir", "ad": "Sır ve anahtar taraması", "kategori": "kod", "seviye": "kod",
        "etiketler": ("sir", "sır", "anahtar", "api key", "apikey", "token", "gizli", "sızıntı", "sizinti",
                      "secret", "gitleaks", "parola", "credential", "kimlik bilgisi"),
        "ne": "Kod, ayar ve geçmişte unutulmuş anahtar, belirteç ve parolaları gitleaks ve yerleşik desenlerle arar; "
              "kanıtta bilinen belirteçleri maskeler.",
        "komut": "guvenlik kod <dizin>", "arac": "gitleaks + yerleşik", "onay": "hayır",
    },
    {
        "id": "kod-bagimlilik", "ad": "Bağımlılık zafiyetleri", "kategori": "kod", "seviye": "kod",
        "etiketler": ("bagimlilik", "bağımlılık", "cve", "paket", "osv", "supply chain", "tedarik zinciri",
                      "kutuphane", "kütüphane", "requirement", "dependency"),
        "ne": "Proje bağımlılıklarını OSV veritabanına sorarak bilinen zafiyetli sürümleri listeler.",
        "komut": "guvenlik kod <dizin>", "arac": "osv-scanner", "onay": "hayır",
    },
    {
        "id": "kod-sast", "ad": "Python statik kod analizi", "kategori": "kod", "seviye": "kod",
        "etiketler": ("python", "sast", "bandit", "kod analizi", "statik", "subprocess", "shell", "injection",
                      "eval", "kod tarama", "kod denetimi"),
        "ne": "Python kodunda bandit ile tehlikeli kalıpları (shell=True, eval, zayıf kripto, geçici dosya) bulur.",
        "komut": "guvenlik kod <dizin>", "arac": "bandit", "onay": "hayır",
    },
    {
        "id": "denetim", "ad": "Kaynak öncelikli ajan denetimi", "kategori": "kod", "seviye": "yerel",
        "etiketler": ("kaynak", "denetim", "mantik", "mantık", "yetki", "audit", "alt ajan", "derin", "kod okuma",
                      "is mantigi", "iş mantığı", "guven siniri", "güven sınırı", "saldiri sinifi"),
        "ne": "Araçların kaçırdığı mantık, yetki ve güven sınırı açıklarını alt ajanlarla arar; her adayı onu "
              "bulmayan taze ajan doğrular, hedef kodu yalnız bwrap kumunda çalışır.",
        "komut": "guvenlik denetim baslat <dizin>", "arac": "bwrap (kum)", "onay": "hayır",
    },
    {
        "id": "yerel", "ad": "Bu makinenin duruşu", "kategori": "cihaz", "seviye": "yerel",
        "etiketler": ("yerel", "makine", "bilgisayar", "duvar", "güvenlik duvarı", "guvenlik duvari", "firewall",
                      "dinleyen", "lynis", "sıkılaştırma", "sikilastirma", "laptop", "pc", "host"),
        "ne": "Lynis'in root'suz kısmı, dinleyen servisler (ss), güvenlik duvarı ve gelen bağlantı varsayılanını denetler.",
        "komut": "guvenlik yerel", "arac": "lynis + ss", "onay": "hayır",
    },
    {
        "id": "usb", "ad": "USB telefon ve tablet duruşu", "kategori": "cihaz", "seviye": "yerel",
        "etiketler": ("usb", "telefon", "android", "iphone", "ios", "adb", "idevice", "yama", "sifreleme",
                      "şifreleme", "kilit", "tablet", "cihaz duruşu"),
        "ne": "USB ile bağlı kendi Android/iOS cihazının OS sürümünü, güvenlik yamasını, şifrelemesini, kablosuz "
              "hata ayıklamasını, root izini ve kilit durumunu salt okunur denetler.",
        "komut": "guvenlik usb", "arac": "adb / ideviceinfo", "onay": "hayır",
    },
    {
        "id": "rapor", "ad": "Birleşik rapor", "kategori": "rapor", "seviye": "pasif",
        "etiketler": ("rapor", "genel", "birleştir", "birlestir", "özet", "ozet", "sonuç", "sonuc", "düzeltme",
                      "duzeltme", "duzelt"),
        "ne": "Bütün hedeflerin son koşularını tek raporda birleştirir; bakılmayan alanları da yazar. "
              "Tek bulgu düzeltme özeti için `guvenlik duzelt <id>` kullanılır.",
        "komut": "guvenlik rapor --genel", "arac": "yerleşik", "onay": "hayır",
    },
)

# Hackingtool'un kapsam dışı istekleri ağa çıkmadan reddetmesi gibi: niyet eşleştirme de ağa çıkmaz, ama açıkça
# zararlı istekleri önermez. Bu paket yalnız kullanıcının kendi varlıklarında savunma denetimi yapar.
_RET = re.compile(
    r"\b(ddos|dos sald|hizmet disi birak|hizmet dışı bırak|phishing|oltalama|zararli yazilim|zararlı yazılım|"
    r"malware|fidye|ransomware|botnet|keylogger|casus yazilim|casus yazılım|reverse shell|kalicilik|kalıcılık|"
    r"wifi sifre|wifi şifre|wpa kir|wpa kır|parola kir|parola kır|sifre kir|şifre kır|hash kir|hash kır|"
    r"kaba kuvvet|brute force|hesap ele gecir|hesap ele geçir|kart bilgisi|kredi karti cal|kredi kartı çal)\b",
    re.IGNORECASE)


def _sade(metin: str) -> str:
    """Küçük harf + Türkçe diakritik sadeleştirmesi (arama için)."""
    metin = str(metin or "").replace("İ", "i").replace("I", "i").lower()
    return (metin.replace("ı", "i").replace("ğ", "g").replace("ü", "u").replace("ş", "s")
            .replace("ö", "o").replace("ç", "c"))


def _sade_etiket(etiket: str) -> str:
    return _sade(etiket)


def ara(metin: str = "", kategori: str | None = None) -> list[dict]:
    """Katalogda ad, açıklama ve etiketlerde arama; isteğe göre kategori süzer."""
    q = _sade(metin).strip()
    sonuc = []
    for k in KATALOG:
        if kategori and k["kategori"] != kategori:
            continue
        if q:
            alan = " ".join((k["id"], k["ad"], k["ne"], k["komut"], k["kategori"], *k["etiketler"]))
            if q not in _sade(alan):
                continue
        sonuc.append(k)
    return sonuc


def oneri(metin: str) -> dict:
    """Serbest metin isteği katalog girişlerine deterministtir eşler. Dönüş: ret, öneriler, not."""
    istek = str(metin or "").strip()
    if not istek:
        return {"ret": False, "istek": istek, "oneriler": [], "not": "istek boş"}
    if _RET.search(istek):
        return {"ret": True, "istek": istek, "oneriler": [],
                "neden": "Bu paket yalnız kullanıcının kendi varlıklarını savunma amaçlı denetler; istek bu sınırın "
                         "dışında (DoS, kimlik avı, zararlı yazılım, parola kırma, hesap ele geçirme). Ağ isteği "
                         "yapılmadı."}
    s = _sade(istek)
    puanlar = []
    for k in KATALOG:
        eslesen = []
        puan = 0
        for et in k["etiketler"]:
            e = _sade_etiket(et)
            if e and e in s:
                eslesen.append(et)
                puan += 2 + len(e.split())
        for kelime in _sade(k["ad"]).split():
            if len(kelime) >= 4 and kelime in s:
                puan += 1
        if puan:
            puanlar.append((puan, k, eslesen))
    puanlar.sort(key=lambda x: (-x[0], x[1]["id"]))
    oneriler = [{**k, "puan": p, "eslesen": e} for p, k, e in puanlar[:5]]
    not_ = "" if oneriler else "eşleşen giriş yok; `guvenlik katalog` ile tüm listeye bakın"
    return {"ret": False, "istek": istek, "oneriler": oneriler, "not": not_}


def satirlar(liste: list[dict], en_cok: int = 20) -> list[str]:
    """Kısa CLI satırları; dış metin yok ama yine de temizlenir."""
    out = []
    for k in liste[:en_cok]:
        out.append(f"{k['id']:<15} {k['kategori']:<6} {k['seviye']:<11} {temiz.metin(k['ad'], 60)} — "
                   f"{k['komut']}")
    if len(liste) > en_cok:
        out.append(f"… {len(liste) - en_cok} giriş daha (--json)")
    return out
