# Rosa Tikitoko

Uzun videolardan TikTok klibi çıkaran uygulama. Linki yapıştırırsın ya da indirdiğin videoyu seçersin, istediğin yeri kesersin, altyazı kendiliğinden gelir. Hazır klip telefonuna geçer, oradan paylaşırsın.

Kendi bilgisayarında çalışır ve tarayıcıda açılır. Üyelik, filigran ya da süre sınırı yok.

![Düzenleme ekranı](docs/duzenle.jpg)

## Başlat

1. Bu sayfadaki **Code** düğmesinden **Download ZIP** ile indir ve klasörü aç.
2. Klasördeki başlatıcıya çift tıkla.
   - **Windows:** `baslat.bat`. "Windows kişisel bilgisayarınızı korudu" çıkarsa "Ek bilgi"ye, sonra "Yine de çalıştır"a bas.
   - **Mac:** `baslat.command`. Mac açmaya izin vermezse Terminal'i aç, `sh` yazıp bir boşluk bırak, dosyayı pencereye sürükle ve Enter'a bas.
   - **Linux:** terminalde `./baslat.command`.
3. Tarayıcıda http://localhost:8765 açılır. Açılan siyah pencereyi kullandığın sürece kapatma.

İlk açılışta gerekli parçalar iner (yaklaşık 200 MB), sonrakiler birkaç saniye sürer. İlk altyazıda bir kereliğine altyazı modeli de iner (1,6 GB, istersen Ayarlar'dan daha küçüğünü seç).

Windows 10 ve üstü, macOS 14 ve üstü (Intel Mac'te 13), güncel bir Linux yeterli.

## Kullan

### 1. Bul

- **Linkten:** YouTube, Kick ya da Twitch linkini yapıştır, geçmiş yayın da olur klip de. Videonun tamamı inmez. İzlerken akar, yalnızca kestiğin bölüm tam kalitede iner.
- **Bilgisayardan:** videoyu seç ya da sayfaya sürükle. Son indirdiklerin ana sayfada hazır bekler. Dosya kopyalanmaz, yerinde kullanılır.
- **Öneriler** sekmesi sesin yükseldiği yerleri, YouTube'da ayrıca en çok tekrar izlenen anları gösterir. Saatlerce süren yayınlarda sesin tamamı değil, yayına eşit yayılmış parçaları dinlenir (en çok 150 MB). Bu yüzden kısa bir an gözden kaçabilir.
- **Konuşma** sekmesinde söylenen bir sözü arayıp o ana gidersin. YouTube'da hazır altyazı kullanılır. Kick ve Twitch'te konuşmayı bilgisayarın yazıya döker: uzun yayında bu hem uzun sürer hem de yayının bütün sesini indirir. Klip kesmek için gerekmez.
- Sarı bıçakları başa ve sona sürükle, **Kes ve düzenle**'ye bas. **Kes, burada kal** ile aynı videodan art arda klip çıkarırsın, onlar arkada hazırlanır.

### 2. Düzenle

- **Metin:** kelimeye tıkla. Yazıyı düzelt, o sözü videodan kes, yalnızca yazıda gizle ya da sansürle. Shift ile tıklayınca seçim uzar. Altyazı boş ya da anlamsız geldiyse üstteki dönen okla konuşulan dili seçip baştan çıkar.
- **Kadraj:** dikey videoya sığdırmanın dört yolu var: doldur, yüzü takip et, kamera ve oyun (üstte kamera, altta oyun), sığdır. Köşedeki kamerayı ve yüzleri kendisi bulur.
- **Altyazı:** sekiz hazır stil. Renk, boyut, yer ve yazı tipi değişir. Son kullandığın görünüm sonraki klipte hazır gelir.
- **Yazılar:** baştaki dikkat çeken cümle ve kullanıcı adın.
- **Ses:** sessizlikleri tek düğmeyle at, hızı değiştir, küfürleri sustur ya da biple.

Önizlemede ne görüyorsan video da öyle çıkar. **TikTok düğmeleriyle gör**, yazıların uygulamanın düğmeleri altında kalıp kalmadığını gösterir. Her değişiklik kendiliğinden kaydedilir.

### 3. Paylaş

**Paylaş**'a basınca 1080 × 1920 video hazırlanır.

- **Telefondan:** ekrandaki kare kodu telefonunla okut. Video ve açıklama açılır, galeriye kaydedip TikTok'ta paylaşırsın.
- **Bilgisayardan:** TikTok'un yükleme sayfası ve videonun klasörü birlikte açılır, açıklama panoya kopyalanır.

Son dokunuş sende kalır. TikTok, denetiminden geçmemiş uygulamaların gönderilerini yalnızca gizli yayımlatıyor, bu yüzden uygulama senin adına paylaşmaz.

## Bütün uygulamayı telefonda kullan

Sağ üstteki telefon simgesine bas ve kodu okut. Telefon bilgisayarla aynı Wi-Fi'da olmalı, bilgisayar da açık kalmalı. Kodda sana özel bir anahtar var, onu taşımayan cihazlar giremez.

Windows ya da Mac ağ erişimi için izin isterse özel ağda izin ver. Telefondan erişimi tamamen kapatmak istersen başlatıcıyı `--only-this-computer` ile çalıştır.

## Yapay zekâ

- **Altyazı** bilgisayarında çıkar (Whisper). Videon ve sesin hiçbir yere gönderilmez. Yavaş geliyorsa Ayarlar'da "Hızlı" modeli seç.
- **Claude** isteğe bağlıdır: uzun videoda en iyi anları seçer, paylaşım metnini yazar. Ona yalnızca konuşmanın metni gider ve kullanım ücreti kendi Claude hesabından düşer. Bilgisayarında bir kez giriş yap ya da anahtarını Ayarlar'a yapıştır:

  ```
  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
  ```

  Hesabın yoksa **hazır soruyu kopyala** ile aynı soruyu kullandığın herhangi bir yapay zekâ sohbetine sorabilirsin.

## Kısayollar

| Tuş | Ne yapar |
| --- | --- |
| Boşluk | Oynatır, durdurur |
| Sol ve sağ ok | Bir saniye geri, ileri |
| `,` ve `.` | Tek kare geri, ileri |
| I ve O | Başı ve sonu buraya koyar |
| Delete | Seçimi videodan keser, kesiliyse geri koyar |
| Enter | Seçili kelimeyi düzeltir |
| Ctrl + Z | Geri alır (Mac'te ⌘Z) |
| Ctrl + tekerlek | Zaman çizelgesini yakınlaştırır |

## Sorun çıkarsa

- **Link açılmıyor:** uygulamayı kapatıp yeniden aç. Siteler sık değişir, başlatıcı günde bir kez site desteğini (yt-dlp) günceller.
- **YouTube giriş istiyor ya da video üyelere özel:** Ayarlar'da, o siteye giriş yaptığın tarayıcıyı seç. Windows'ta Chrome çoğu zaman izin vermez, Firefox çalışır.
- **Video yarıda duruyor ya da açılmıyor:** ekrandaki **Tekrar dene**'ye bas. Site linkin süresini doldurduysa yenisi alınır.
- **Telefon sayfayı açamıyor:** ikisi de aynı Wi-Fi'da mı, VPN kapalı mı, güvenlik duvarı izin verdi mi diye bak.
- **Windows'ta altyazı motoru açılmıyor:** [Microsoft'un şu paketini](https://aka.ms/vs/17/release/vc_redist.x64.exe) kur.

## Dosyaların

Her şey kullanıcı klasöründeki `RosaTikitoko` içinde durur: hazır videolar `klipler`, düzenlemeler `projeler`, altyazı modeli `modeller` klasöründe. Başka yere taşımak için `ROSA_HOME` ortam değişkenini ayarla.

Uygulamayı güncellemek için ZIP'i yeniden indir, kliplerin bundan etkilenmez. Kaldırmak için uygulamanın klasörünü ve `RosaTikitoko` klasörünü silmen yeter.

Yalnızca kullanma hakkın olan videolardan klip çıkar. Başkasının yayınını paylaşacaksan iznini al.

## Geliştirenler için

Python 3.11 ve üstü, [uv](https://docs.astral.sh/uv/) ile. Arayüzün derleme adımı yok.

```
uv sync
uv run rosa --no-browser
uv run pytest
```

| Yer | İçinde ne var |
| --- | --- |
| `rosa/sources` | Linkleri okuma, akan önizleme |
| `rosa/media` | Kesme, kadraj, ses, son video |
| `rosa/captions` | Altyazıları gruplama ve çizme, stiller |
| `rosa/ai` | Whisper, yüz bulma, öneriler, Claude |
| `rosa/web` | Arayüz (Preact, derlemesiz) |
| `tools` | Başlatma ve arayüz kütüphanelerini yenileme |

`rosa/media/framing.py` ile `rosa/web/js/framing.js` aynı hesabı yapar, birini değiştirince diğerini de değiştir. Yazı tiplerinin ve kütüphanelerin lisansları yanlarında durur.
