# TexForge — self-hosted LaTeX editor

Overleaf'in ücretli/Docker'lı yollarına gerek kalmadan, makaleleri derleyen **tectonic**
üstüne kurulmuş hafif bir web editör. Kod tamamen yerel: CodeMirror + PDF görüntüleyici
`static/`'ten servis edilir, hiçbir CDN'e çıkılmaz.

## Neden
- Makaleler zaten tectonic ile derleniyor → editörde gördüğün PDF, makalenin gerçek PDF'i.
- Docker/root gerekmez; bağımlılık yalnız Flask (+ waitress).
- Kod bizim: sürüm-geçmişi, RAG/LLM entegrasyonu gibi eklentiler sonradan konabilir.

## Kurulum
```bash
git clone https://github.com/RsGoksel/Latex_Editor.git && cd Latex_Editor
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python app.py
```
Başlangıçta terminale **erişim anahtarı** yazılır (`auth token: ...`). Tarayıcıda editör ilk
açılışta bunu bir kez sorar, `localStorage`'da tutar.

## Kullanım
Üstteki seçiciden proje seç → soldan dosya aç → düzenle → **Derle (⌘/Ctrl+Enter)** → sağda PDF.
Kaydet ⌘/Ctrl+S. "Log" düğmesi tectonic çıktısını açar.

`+ proje`: ad + dizin yolu (boş yol → `projects/` altında yeni boş proje). Kayıtlar
`projects.json`'a yazılır (kopyalama yok, yerinde düzenleme).

## Güvenlik
Sunucu 0.0.0.0'da dinleyebildiği için iki katman var:

1. **Token kapısı** — her `/api/*` çağrısı paylaşılan sırrı taşımak zorunda (`X-Auth` başlığı
   ya da `?token=`). Sır `TEXFORGE_TOKEN`'dan gelir; yoksa ilk açılışta `~/.texforge_token`
   (mod 0600) içine üretilip yazılır. Anahtarsız istek **401**.
2. **Kayıt allowlist'i** — bir dizin ancak `TEXFORGE_ROOTS` içindeki bir kökün altındaysa proje
   olarak kaydedilebilir (varsayılan: `projects/` + `~/Speech`). Böylece biri `~` ya da `/`
   kaydedip dosya API'siyle sır okuyamaz. İzin dışı kök **403**.
3. **Yol-kaçış koruması** — istemciden gelen her yol proje köküne göre resolve edilir; kök
   dışına çıkan (`../../etc/passwd`) reddedilir.

Yazma yalnız metin uzantılarında (`.tex/.bib/.sty/...`); `.log/.aux` salt-okunur; ikili
dosyalar açılmaz. Eşzamanlı derleme `MAX_COMPILES` ile sınırlıdır. Arayüzde dosya/proje
adları HTML-kaçışıyla basılır (stored-XSS koruması).

> Bu katmanlar, editörün geçmiş bir sürümündeki gerçek bir açığa karşı eklendi: auth'suz
> haliyle ağdaki biri rastgele dizini kaydedip düz-metin sırları (ör. PAT) okuyabiliyordu.
> Artık kapalı ve regresyon testleriyle doğrulandı.

## Ortam değişkenleri
| değişken | varsayılan | ne |
|---|---|---|
| `TEXFORGE_TOKEN` | otomatik (`~/.texforge_token`) | erişim anahtarı |
| `TEXFORGE_HOST` | `0.0.0.0` | bağlanma adresi (yalnız yerel için `127.0.0.1`) |
| `TEXFORGE_PORT` | `7000` | port |
| `TEXFORGE_ROOTS` | `projects/` + `~/Speech` | kaydedilebilir kökler (`:` ayraçlı) |

## Doğrulandı (2026-07-25)
- Auth kapısı: tokensiz kayıt/okuma/PDF → 401. ✓
- Allowlist: token'la `~` kaydı → 403; `~/Speech` altı → ok. ✓
- Yol-kaçış: `../../../../etc/passwd` → reddedildi. ✓
- Meşru akış: liste/oku/derle (rc=0, 3.3 sn) + token'lı PDF (200, application/pdf). ✓
