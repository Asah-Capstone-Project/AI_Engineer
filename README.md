# 🍌 Bananettes RAG Chatbot API

API (FastAPI) untuk chatbot tanya-jawab SOP Bananettes. Logika RAG-nya sama dengan notebook
(parsing PDF terstruktur → chunking per bagian → embedding bge-m3 + BM25 → RRF → reranker → ambang skor),
dengan dua perubahan: **LLM memakai Gemini API** (bukan Qwen lokal) dan **riwayat chat disimpan per sesi** (Neon/PostgreSQL).

## Struktur

```
doc/                  <- TARUH PDF SOP DI SINI
app/
  config.py           pengaturan (dibaca dari .env)
  parsing.py          parsing PDF            (dari notebook, tidak diubah)
  chunking.py         chunking + PENGETAHUAN_TAMBAHAN
  indexing.py         embedding FAISS + BM25, simpan/muat indeks ke storage/
  models.py           memuat model embedding & reranker
  retrieval.py        hybrid search -> RRF -> rerank -> ambang skor
  prompts.py          system prompt, prompt rewrite, pesan baku
  llm.py              pemanggil Gemini (retry, fallback)
  chatbot.py          alur RAG lengkap (stateless)
  history.py          riwayat chat: Neon PostgreSQL / memori
  schemas.py          kontrak request & response
  main.py             aplikasi FastAPI
scripts/
  build_index.py          bangun indeks + lihat daftar chunk
  evaluate_retrieval.py   uji recall retrieval (sama seperti cell 10 notebook)
  chat_cli.py             chat di terminal
tests/test_smoke.py   tes alur lengkap tanpa unduh model / tanpa Gemini
```

## Menjalankan di komputer sendiri

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                     # lalu isi GEMINI_API_KEY (dan lainnya)

# 1) masukkan PDF SOP ke folder doc/
# 2) bangun indeks & periksa daftar chunk (unduhan model pertama kali beberapa menit)
python scripts/build_index.py
# 3) pastikan kualitas retrieval sama dengan notebook (target recall ~100%)
python scripts/evaluate_retrieval.py
# 4) coba ngobrol di terminal
python scripts/chat_cli.py --debug
# 5) jalankan API
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Swagger (bisa dicoba langsung): http://localhost:8000/docs

**Jika dokumen berubah:** tambah / ganti / hapus PDF di `doc/`, lalu restart server. Perubahan terdeteksi
otomatis (sidik jari isi PDF) dan indeks dibangun ulang sendiri. Teks yang hanya ada di gambar dalam PDF
diketik ulang di `PENGETAHUAN_TAMBAHAN` (`app/chunking.py`).

## Kontrak API (untuk tim Full Stack)

Semua endpoint selain `/health` butuh header `X-API-Key: <API_KEY>` (jika `API_KEY` diisi).

| Method | Path | Fungsi |
|---|---|---|
| GET | `/health` | `status`: `loading` / `ready` / `error` (model dimuat di latar belakang saat server start) |
| POST | `/chat` | Kirim pertanyaan, dapat jawaban + sumber |
| GET | `/history/{session_id}` | Riwayat percakapan satu sesi (maks. 100 giliran terakhir) |
| POST | `/reset` | Hapus riwayat satu sesi (mulai percakapan baru) |

**POST /chat**

```json
// request  (session_id dikosongkan pada pesan pertama)
{ "message": "Apa yang harus dilakukan jika ada bahan baku kedaluwarsa?", "session_id": null }

// response
{
  "session_id": "3f2b8c1e9a7d4e5f8b6a0c1d2e3f4a5b",
  "answer": "1. Pisahkan bahan yang rusak atau kedaluwarsa dari bahan lain [1] ...",
  "sources": [
    { "ref": 1, "document": "SOP - Inventory", "section": "Penanganan Bahan Baku Rusak atau Kedaluwarsa", "page": "3" }
  ],
  "found": true,
  "standalone_question": "Apa yang harus dilakukan jika ada bahan baku yang kedaluwarsa?",
  "elapsed_seconds": 2.41
}
```

- Simpan `session_id` dari respons pertama dan kirim lagi di pesan berikutnya agar pertanyaan lanjutan ("yang kedua?", "itu siapa?") dipahami. Format: 8–64 karakter huruf/angka/`_`/`-`.
- `ref` pada `sources` cocok dengan penanda `[1]`, `[2]` di dalam `answer` (bisa dijadikan tautan / tooltip).
- `found = false` berarti jawaban tidak ada di dokumen (atau sekadar sapaan). Berguna untuk mencatat pertanyaan yang belum terjawab.
- Kode error: `401` API key salah · `422` input tidak valid · `429` terlalu banyak permintaan · `502` Gemini bermasalah · `503` chatbot masih dimuat / gagal dimuat (ada header `Retry-After`).

```bash
curl -X POST https://<url-render>/chat \
  -H "Content-Type: application/json" -H "X-API-Key: $API_KEY" \
  -d '{"message":"Apakah Bananettes menerima pembayaran COD?"}'
```

> ⚠️ **Jangan menaruh `API_KEY` di kode frontend / browser** — siapa pun bisa melihatnya. Di Vercel, panggil API ini dari
> *server side* (Next.js Route Handler / Server Action / API route) dan simpan `API_KEY` sebagai environment variable
> Vercel. Browser memanggil route milik website sendiri, bukan langsung ke Render. (Dengan pola ini `ALLOWED_ORIGINS` tidak diperlukan.)

## Deploy: Render + Neon + Vercel (tanpa Docker)

1. **Neon**: buat project → salin *connection string* (pilih yang **pooled**) → jadi `DATABASE_URL`. Tabel dibuat otomatis.
2. **GitHub (repository PRIVATE)**: push proyek ini **beserta PDF di `doc/`** (Render membangun dari Git; dokumen SOP bersifat internal).
3. **Render**: *New → Blueprint* (memakai `render.yaml`) atau *New → Web Service* dengan:
   - Build command: `pip install -r requirements.txt && python scripts/build_index.py`
   - Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health check path: `/health`
   - Environment: `PYTHON_VERSION=3.12.8`, `HF_HOME=/opt/render/project/src/.hf_cache`, `GEMINI_API_KEY`, `API_KEY`, `DATABASE_URL`, (`TORCH_DTYPE=bfloat16` untuk menghemat RAM)
4. **Vercel**: simpan `RAG_API_URL` dan `RAG_API_KEY` sebagai environment variable, panggil dari server side (lihat peringatan di atas).

### Memori (RAM) & biaya — penting
Model embedding (bge-m3) dan reranker (bge-reranker-v2-m3) masing-masing ±570 juta parameter. Dalam float32 keduanya
butuh beberapa GB RAM, jadi **instance gratis/Starter (512 MB) pasti tidak cukup**. `render.yaml` memakai
`TORCH_DTYPE=bfloat16` (memangkas RAM ±50%) pada plan `pro` (4 GB); bila log menunjukkan out-of-memory, naikkan ke
`pro plus` (8 GB). Setelah mengubah `TORCH_DTYPE`, jalankan `python scripts/evaluate_retrieval.py` untuk memastikan recall tidak turun.
Cek harga & spesifikasi terbaru di halaman Render.

### Biaya Gemini
Satu pertanyaan = 2 panggilan LLM (tulis ulang query memakai model hemat `gemini-3.5-flash-lite`, lalu jawaban memakai
`gemini-3.6-flash`). Untuk menekan biaya: set `USE_QUERY_REWRITE=false` (kualitas pertanyaan lanjutan sedikit turun),
dan pasang batas anggaran/kuota di Google AI Studio. `RATE_LIMIT_PER_MINUTE` hanya pembatas sederhana di memori server.

## Tuning (via `.env`, tanpa ubah kode)

| Gejala | Yang diubah |
|---|---|
| "Tidak ditemukan" padahal ada di dokumen | turunkan `RERANK_MIN_SCORE` (mis. 0.01), naikkan `TOP_K_FINAL` ke 6–8 |
| Bot menjawab di luar dokumen | naikkan `RERANK_MIN_SCORE` (0.08–0.15) |
| Pertanyaan lanjutan salah paham | pastikan `USE_QUERY_REWRITE=true`, naikkan `MEMORY_TURNS` |
| Jawaban kurang bagus | `GEMINI_THINKING_LEVEL=low`, atau edit aturan di `app/prompts.py` |
| Model Gemini berubah / dihentikan | ganti `GEMINI_MODEL` / `GEMINI_MODEL_REWRITE` |

## Pengujian

```bash
pip install pytest httpx
pytest -q          # 15 tes, alur lengkap dengan model & Gemini tiruan (tidak perlu internet/API key)
```
