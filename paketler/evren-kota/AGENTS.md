# evren-kota — kurulum talimatı (LLM için)

Bu klasör, EvrenLLM hesaplarının kotasını OpenChamber'ın **Kullanım** sayfasında yüzde olarak gösteren bir
OpenChamber uzantısıdır. Kullanıcı seni bu klasöre yönlendirdiyse görevin şudur: kullanıcının EvrenLLM
kurulumunu kontrol et, eksik ya da hatalı olanı düzelt, uzantıyı kullanıma hazırla ve kullanıcıya
OpenChamber'a nasıl ekleyeceğini anlat. Kullanıcının bir şey yazmasına gerek kalmamalı. Kullanıcıyla
Türkçe konuş.

## Kesin kurallar

- **API anahtarını hiçbir zaman yazdırma, dosyaya yazma, günlüğe basma, sohbette isteme.** Anahtarı yalnız
  aşağıdaki doğrulama komutu belleğinde kullanır; çıktıda anahtar görünmez.
- Kullanıcının OpenCode ayar dosyasını değiştirmeden önce yanına yedek al (`opencode.json.yedek-<tarih>`).
  Ayar dosyasında yalnız EvrenLLM sağlayıcılarına dokun; başka hiçbir alanı silme ya da yeniden biçimleme.
- Bu klasörde yalnız `package.json` içindeki `openchamber.contributes.quota.providers` listesini değiştir.
  Servis kodu (`service/main.js`) hesap adı bilmez, düzenleme gerektirmez.

## 1. EvrenLLM sağlayıcılarını bul

OpenCode'un genel ayar dosyası: `~/.config/opencode/opencode.json` (ya da `opencode.jsonc`; `OPENCODE_CONFIG`
ortam değişkeni varsa o dosya). Bir sağlayıcı EvrenLLM'dir, adresi `evren-llmapi.ssyz.org.tr` içeriyorsa:

- OpenCode 2.x: `providers.<id>.settings.baseURL`
- eski biçim (OpenCode 1.x): `provider.<id>.options.baseURL`

Bulduğun her `<id>` bir hesaptır (bir kişinin birden çok hesabı olabilir).

## 2. Anahtar kayıtlı mı?

Anahtarlar ayar dosyasında değil, OpenCode'un kimlik deposunda durur. Gizli değer göstermeden kontrol et:

```sh
opencode api get /api/integration | node -e 'let s="";process.stdin.on("data",c=>s+=c).on("end",()=>{for(const i of JSON.parse(s).data)if(i.connections.length)console.log(i.id,i.connections.map(c=>c.type).join(","))})'
```

Listede görünen id'lerin anahtarı vardır. `opencode api` yoksa (OpenCode 1.x) `opencode auth list` kullan.

## 3. Doğrula (anahtarı göstermeden)

Her hesap için kotayı oku. Komut yalnız HTTP durumunu ve yüzdeleri yazar; `HESAP` yerine id'yi koy:

```sh
HESAP=evren; opencode api get /api/credential | node -e '
let s="";process.stdin.on("data",c=>s+=c).on("end",async()=>{
const c=JSON.parse(s).data.find(x=>x.integrationID===process.argv[1]&&x.active);
if(!c){console.log("anahtar yok");return}
const r=await fetch("https://evren-llmapi.ssyz.org.tr/v1/quota",{headers:{Authorization:"Bearer "+c.value.key}});
const q=r.ok?await r.json():{};
console.log("HTTP",r.status,"günlük %"+Math.floor(100*q.daily_used_tokens/q.daily_limit_tokens),"hız %"+Math.floor(100*q.used_tokens/q.cap))})' "$HESAP"
```

`HTTP 200` beklenir. `401` anahtarın yanlış ya da iptal edildiğini gösterir: kullanıcıya anahtarı
OpenChamber'da yenilemesini söyle.

## 4. Eksik ya da hatalı olanı düzelt

- **Hiç EvrenLLM sağlayıcısı yoksa:** `sablon/opencode-saglayici.json` içindeki `evren` sağlayıcısını ayar
  dosyasının `providers` alanına ekle (eski biçimde `provider` alanına, `settings` yerine `options` ile).
  Sonra kullanıcıdan anahtarı **OpenChamber → Ayarlar → Provider'lar** ekranında `evren` sağlayıcısına
  girmesini iste (ya da terminalde `opencode auth login`). Anahtarı sohbette isteme. Anahtar girilince 2. ve
  3. adımı tekrarla.
- **Adres hatalıysa** (`/v1` eksik, `http://`, sonda fazladan `/`): `https://evren-llmapi.ssyz.org.tr/v1`
  olarak düzelt.
- **Modellerde `limit` ya da `capabilities` eksikse:** şablondaki aynı adlı modelin değerleriyle doldur.
  Bu değerler `GET /v1/models` yanıtından alınmıştır; şablonda olmayan modellere dokunma.

## 5. Uzantıyı hazırla

1. `package.json` → `openchamber.contributes.quota.providers` listesine anahtarı kayıtlı EvrenLLM
   id'lerini yaz (en çok 16, alfabetik sırayla). Anahtarı olmayan id'yi yazma.
2. `node --test` çalıştır; testler geçmeli (Node 18+).

## 6. Kullanıcıya bildir

Kısa bir özet ver: bulunan hesaplar, yapılan düzeltmeler (yedeğin yolu dahil), doğrulama sonucu ve uzantının
eklenmeye hazır olduğu. Ardından şu adımları ver; klasör yolu olarak bu klasörün **tam yolunu** yaz:

1. OpenChamber → **Ayarlar** → **Uzantılar** → **Uzantı ekle**.
2. **Klasör, ZIP veya URL** alanına bu klasörün yolunu yapıştır (ya da **Klasöre göz at** ile seç) → **Ekle**.
3. Açılan **"EvrenLLM izin verilsin mi?"** penceresinde, uzantıya anahtarı verilecek hesapların listesini
   gör ve **İzin ver ve etkinleştir**'e bas.
4. **Ayarlar** → **Kullanım** sayfasında **EvrenLLM** kartı her hesap için bir satır gösterir: günlük kota
   (hız sınırı satırı varsayılan pasiftir). Çubuk %80'de sarı, %95'te kırmızı olur.

Uzantı daha önce eklendiyse ve hesap listesi değiştiyse OpenChamber yeni listeyi yeniden onaya getirir.
Kart görünmezse uzantıyı Uzantılar sayfasında kapatıp açmayı ya da OpenChamber'ı yeniden başlatmayı öner.
