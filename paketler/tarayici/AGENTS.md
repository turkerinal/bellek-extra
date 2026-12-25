# tarayici — kurulum talimatı (LLM için)

`bellek web` ve `bellek zamanla --web` komutlarının tarayıcı sürücüsü. Bu paketi yalnız kullanıcı isteyince kurun.
Görev döngüsü, yetkiler ve onaylar bellek motorundadır; bu paket yalnız tarayıcıyı, site süzgecini ve oturumları taşır.

## Kesin kurallar

- Bu klasördeki kod doğrudan çalıştırılmaz. Motor onu kullanıcının onayıyla kasanın korunan `.bellek/surucu/` klasörüne
  kopyalar ve yalnız o kopyayı kullanır. O klasöre elle yazmayın.
- Kullanıcının parolasını, doğrulama kodunu ya da çerezlerini istemeyin, okumayın, yazdırmayın.
  `~/.local/share/bellek/tarayici/` altındaki oturum dosyalarını açmayın.
- `agent-browser` ya da Firefox eksikse adını ve kaynağını yazıp kullanıcıya sorun; kendiniz kurmayın.

## Gerekenler

Linux, `web surucu` komutu olan bir bellek sürümü, `agent-browser` (0.45.1 ile denendi), Firefox (oturum için gerekli) ya da Chromium
(yalnız hesapsız görevler), claude ya da opencode.

## Kurulum

```sh
./bellek extra kur tarayici
./bellek web surucu ac      # kullanıcının onayını ister (4 haneli kod)
./bellek web --durum
./bellek web izle           # çalışan web işini salt okunur yerelde izler (görüntü yalnız ağ kafesinde açılır)
```

Paket güncellenince çalışan sürücü değişmez. Yenisine geçmek için `./bellek web surucu ac` yeniden onay ister.

## Kaldırma

`./bellek web oturum liste` ile oturumları gösterip kullanıcının istediklerini `oturum sil` ile silin, sonra
`./bellek web surucu kapat`. Paket klasörünü silmeden önce sorun.

## Sınama

```sh
python3 -m unittest discover -t . -s tests -q                    # bu klasörde; yerel sahte site, dış ağ yok
BELLEK_MOTOR=/yol/bellek python3 -m unittest discover -t . -s tests -q   # motorla birlikte uçtan uca
```

`agent-browser` ya da tarayıcı yoksa gerçek tarayıcı testleri atlanır.
