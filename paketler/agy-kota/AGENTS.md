# agy-kota — kurulum talimatı (LLM için)

Bu klasör, Antigravity CLI'nin (`agy`) kotasını OpenChamber'ın **Kullanım** sayfasında yüzde olarak gösteren bir
OpenChamber uzantısıdır. Dört satır: Gemini ve Claude/GPT havuzlarının 5 saatlik ve haftalık kullanımı. Kullanıcı
seni bu klasöre yönlendirdiyse görevin şudur: `agy` kurulu ve giriş yapılmış mı kontrol et, testleri çalıştır ve
kullanıcıya uzantıyı OpenChamber'a nasıl ekleyeceğini anlat. Kullanıcının bir şey yazmasına gerek kalmamalı.
Kullanıcıyla Türkçe konuş.

## Kesin kurallar

- **agy'nin OAuth belirtecine ya da kimlik dosyalarına hiçbir zaman dokunma**: okuma, kopyalama, yazdırma, sohbette
  isteme. Bu dosyalar kullanıcının Antigravity oturumuna aittir; uzantı onları kullanmaz.
  Kotayı yalnız resmi `agy --sandbox -p "/usage"` komutu okur.
- **Antigravity kimlik bilgilerini başka bir araca verme.** Google şartları Antigravity OAuth'unun üçüncü taraf
  yazılımlarla kullanılmasını yasaklar; belirteci OpenCode sağlayıcısına, başka bir CLI'ye ya da bir API anahtarına
  dönüştürmeye çalışma.
- `agy`'yi **her zaman `--sandbox` ile** çalıştır.
- `agy`'yi kullanıcı adına kurmaya çalışma; resmi olmayan kaynaklardan indirme. Eksikse kullanıcıya resmi
  Antigravity CLI'yi kurmasını söyle.
- Bu klasörde yalnız `package.json` ve gerekirse `service/main.js` değişir; testleri bozacak bir değişiklik yapma.

## 1. agy kurulu ve giriş yapılmış mı?

```sh
agy --version
agy --sandbox -p "/usage"
```

- `agy --version` sürümü yazmalı. Komut bulunamazsa `agy` kurulu değildir: kullanıcıya **resmi Antigravity CLI**'yi
  kurmasını ve bir kez `agy` ile giriş yapmasını söyle, sonra dur. Kendin kurma.
- `agy --sandbox -p "/usage"` model çağrısı yapmaz ve kimlik bilgisi göstermez; yalnız kota satırlarını yazar
  (`grup<TAB>pencere<TAB>kalan%<TAB>sıfırlanma`). Satır görünmüyorsa ya da "giriş yapın" benzeri bir çıktı geliyorsa
  kullanıcıya bir kez `agy` ile giriş yapmasını söyle.
- Çıktıda belirteç, e-posta ya da hesap kimliği görürsen **yazdırma**; yalnız "kota okunuyor" de.

## 2. Testler

```sh
node --test
```

Bu klasörde çalıştır; testler geçmeli (Node 18+). Geçmezse hatayı kullanıcıya kısa biçimde bildir ve düzeltmeden
kuruluma devam etme.

## 3. Kullanıcıya bildir

Kısa bir özet ver: `agy` sürümü, kota komutunun çalıştığı, testlerin geçtiği. Ardından şu adımları ver; klasör yolu
olarak bu klasörün **tam yolunu** yaz:

1. OpenChamber → **Ayarlar** → **Uzantılar** → **Uzantı ekle**.
2. **Klasör, ZIP veya URL** alanına bu klasörün yolunu yapıştır (ya da **Klasöre göz at** ile seç) → **Ekle**.
3. Açılan izin penceresinde uzantının `agy` çalıştıracağını gör ve **İzin ver ve etkinleştir**'e bas.
4. **Ayarlar** → **Kullanım** sayfasında **Antigravity (agy)** kartı 4 satır gösterir: Gemini ve Claude/GPT
   havuzlarının 5 saatlik ve haftalık kullanımı (kullanılan yüzde). Çubuk %50'de sarı, %80'de kırmızı olur.

Kart görünmezse uzantıyı Uzantılar sayfasında kapatıp açmayı ya da OpenChamber'ı yeniden başlatmayı öner.
